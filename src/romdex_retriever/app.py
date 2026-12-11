"""A retriever's HTTP API, built from its manifest and the handlers it registers.

    retriever = Retriever(MANIFEST)

    @retriever.on_search
    def search(request: SearchRequest) -> list[Candidate]: ...

    @retriever.on_fetch
    def fetch(request: FetchRequest, directory: Path) -> Work:
        ...  # check the request here: raise error(...) to refuse it
        return lambda job: download(job, request.candidate.candidate_id, directory)

    app = retriever.app

The manifest's `type`, `contractVersion`, `capabilities` and `checks` follow from what's registered, so they can't
disagree with what the plugin answers.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException, RequestValidationError
from fastapi.responses import JSONResponse, Response

from .contract import (CONTRACT_VERSION, Candidate, FetchRequest, HealthRequest, ListRequest, SearchRequest, dump, error,
                       message)
from .jobs import Jobs, Work
from .staging import env, staging_path

log = logging.getLogger("romdex_retriever")

Settings = dict[str, Any]
Health = Callable[[Settings], dict[str, Any]]
Check = Callable[[Settings], "tuple[bool, str] | dict[str, Any]"]
Search = Callable[[SearchRequest], "list[Candidate | dict[str, Any]]"]
Lister = Callable[[ListRequest], "list[Candidate | dict[str, Any]]"]
Fetch = Callable[[FetchRequest, Path], Work]
Validate = Callable[[Settings], None]

# Set from what's registered; a manifest that sets them itself is refused.
DERIVED = ("type", "capabilities", "checks")
NEEDED = ("id", "name", "version", "description")


class Retriever:
    """A retriever plugin: its manifest, its handlers, the fetches it's running, and the FastAPI app that serves them.

    `staging_root` defaults to the STAGING_ROOT environment variable, else /staging; `parallel_fetches` to
    PARALLEL_FETCHES, else 2. With `cancel`, the default, the plugin declares the cancel capability: its fetches' work
    should call `job.check()` between steps. `lifespan` is FastAPI's, for work the plugin starts with the app.
    """

    def __init__(self, manifest: Mapping[str, Any], *, staging_root: str | Path | None = None,
                 parallel_fetches: int | None = None, cancel: bool = True, lifespan: Any = None):
        if derived := [k for k in DERIVED if k in manifest]:
            raise ValueError(f"The manifest sets {', '.join(derived)}, which the kit sets from what's registered.")
        if missing := [k for k in NEEDED if not manifest.get(k)]:
            raise ValueError(f"The manifest needs {', '.join(missing)}.")
        self.manifest = dict(manifest)
        self.staging_root = Path(staging_root or env("STAGING_ROOT", "/staging"))
        self.jobs = Jobs(parallel_fetches or int(env("PARALLEL_FETCHES", "2")))
        self.cancellable = cancel
        self._health: Health | None = None
        self._search: Search | None = None
        self._list: Lister | None = None
        self._fetch: Fetch | None = None
        self._validate: Validate | None = None
        self._checks: dict[str, tuple[dict[str, str], Check]] = {}
        self.app = FastAPI(title=f"Romdex retriever: {manifest['name']}", version=str(manifest["version"]),
                           lifespan=lifespan)
        self._errors()
        self._routes()

    # Registering handlers. Each returns the function, so they work as decorators.

    def on_health(self, fn: Health) -> Health:
        """`fn(settings)` answers `{"status": "healthy" | "degraded" | "unhealthy", "message": ...}`.

        An error it raises, or one from the settings check, answers unhealthy with its message. Without a handler,
        a plugin whose settings pass is healthy.
        """
        self._health = fn
        return fn

    def on_search(self, fn: Search) -> Search:
        """`fn(request)` returns candidates for `request.target`, best first. Declares the search capability."""
        self._search = fn
        return fn

    def on_list(self, fn: Lister) -> Lister:
        """`fn(request)` returns what arrived by itself, oldest first. Declares the list capability."""
        self._list = fn
        return fn

    def on_fetch(self, fn: Fetch) -> Fetch:
        """`fn(request, directory)` checks the request and returns the work that fetches it into `directory`.

        It runs while Romdex waits for the answer, so an error it raises refuses the fetch. The work it returns runs
        as a job, on the plugin's thread pool.
        """
        self._fetch = fn
        return fn

    def check(self, id: str, title: str, description: str) -> Callable[[Check], Check]:
        """Registers `fn(settings)` as a check, offered in the manifest. It returns `(passed, message)`."""
        def register(fn: Check) -> Check:
            self._checks[id] = ({"id": id, "title": title, "description": description}, fn)
            return fn
        return register

    def validate_settings(self, fn: Validate) -> Validate:
        """`fn(settings)` raises an error, such as `error(400, "...", "invalid-settings")`, for settings that won't do.

        It runs before health, search, list and fetch; not before checks, which may be what helps fill them in.
        """
        self._validate = fn
        return fn

    def describe(self) -> dict[str, Any]:
        """The manifest, as `GET /v1/manifest` answers it."""
        if (self._search or self._list) and not self._fetch:
            raise RuntimeError("The plugin searches or lists but registers no fetch.")
        capabilities = [c for c, on in (("search", self._search), ("list", self._list),
                                        ("cancel", self.cancellable and self._fetch)) if on]
        body = {"type": "retrieval", "contractVersion": CONTRACT_VERSION, **self.manifest, "capabilities": capabilities}
        if self._checks:
            body["checks"] = [entry for entry, _ in self._checks.values()]
        return body

    # The API.

    def _settings(self, settings: Settings) -> Settings:
        if self._validate:
            self._validate(settings)
        return settings

    def _errors(self) -> None:
        @self.app.exception_handler(HTTPException)
        async def contract_error(_: Request, e: HTTPException) -> JSONResponse:
            body = e.detail if isinstance(e.detail, dict) else {"error": str(e.detail)}
            return JSONResponse(body, status_code=e.status_code)

        @self.app.exception_handler(RequestValidationError)
        async def invalid_request(_: Request, e: RequestValidationError) -> JSONResponse:
            problems = "; ".join(f"{'.'.join(str(p) for p in d['loc'][1:]) or 'body'}: {d['msg']}" for d in e.errors())
            return JSONResponse({"error": f"The request isn't as the contract has it: {problems}.",
                                 "code": "invalid-request"}, status_code=400)

        @self.app.exception_handler(Exception)
        async def failure(_: Request, e: Exception) -> JSONResponse:
            log.exception("A request failed")
            return JSONResponse({"error": str(e) or type(e).__name__}, status_code=500)

    def _routes(self) -> None:
        app = self.app

        @app.get("/v1/manifest")
        def manifest() -> dict[str, Any]:
            return self.describe()

        @app.post("/v1/health")
        def health(body: HealthRequest) -> dict[str, Any]:
            try:
                settings = self._settings(body.settings)
                if self._health is None:
                    return {"status": "healthy", "message": "Ready."}
                return self._health(settings)
            except HTTPException as e:
                return {"status": "unhealthy", "message": message(e)}

        @app.post("/v1/checks/{check}")
        def run_check(check: str, body: HealthRequest) -> dict[str, Any]:
            if check not in self._checks:
                raise error(404, f"This plugin has no check called {check}.", "unknown-check")
            try:
                result = self._checks[check][1](body.settings)
            except HTTPException as e:
                return {"passed": False, "message": message(e)}
            if isinstance(result, dict):
                return result
            passed, text = result
            return {"passed": passed, "message": text}

        @app.post("/v1/search")
        def search(body: SearchRequest) -> dict[str, Any]:
            if self._search is None:
                raise error(404, "This plugin doesn't search.", "unsupported")
            self._settings(body.settings)
            return {"candidates": _candidates(self._search(body))[:max(body.limit, 0)]}

        @app.post("/v1/list")
        def list_candidates(body: ListRequest) -> dict[str, Any]:
            if self._list is None:
                raise error(404, "This plugin doesn't list.", "unsupported")
            self._settings(body.settings)
            return {"candidates": _candidates(self._list(body))}

        @app.post("/v1/fetch", status_code=202)
        def fetch(body: FetchRequest) -> dict[str, Any]:
            if self._fetch is None:
                raise error(404, "This plugin doesn't fetch.", "unsupported")
            self._settings(body.settings)
            directory = staging_path(self.staging_root, body.staging_directory)
            if (job := self.jobs.get(body.job_id)) is not None:
                return job.status()  # asked again, such as after a timeout: the fetch is already under way
            work = self._fetch(body, directory)
            directory.mkdir(parents=True, exist_ok=True)
            return self.jobs.start(body.job_id, work).status()

        @app.get("/v1/fetch/{job_id}")
        def status(job_id: str) -> dict[str, Any]:
            if (job := self.jobs.get(job_id)) is None:
                raise error(404, "No such job; the plugin may have restarted.", "unknown-job")
            return job.status()

        @app.delete("/v1/fetch/{job_id}", status_code=204)
        def cancel(job_id: str) -> Response:
            if not self.cancellable:
                raise error(405, "This plugin can't cancel a fetch.", "unsupported")
            if (job := self.jobs.get(job_id)) is None:
                raise error(404, "No such job; the plugin may have restarted.", "unknown-job")
            job.cancelled.set()
            return Response(status_code=204)


def _candidates(found: list[Candidate | dict[str, Any]]) -> list[dict[str, Any]]:
    """The wire form of what a handler found; dicts are read as candidates first, so they're checked the same."""
    return [dump(c if isinstance(c, Candidate) else Candidate.model_validate(c)) for c in found]
