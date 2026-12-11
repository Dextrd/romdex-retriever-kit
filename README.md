# romdex-retriever-kit

What every [Romdex](https://github.com/Dextrd/Romdex) retriever plugin shares: the
[retrieval contract](https://github.com/Dextrd/Romdex/blob/main/docs/guide/writing-a-retriever-plugin.md)'s models,
the fetches in flight, the staging volume, and the HTTP API around them. A plugin writes what's its own: how it
searches, lists and fetches, and its settings.

Retrievers that download with qBittorrent also use
[romdex-retriever-qbit-kit](https://github.com/Dextrd/romdex-retriever-qbit-kit), which is built on this one.

## Using it

Add it to the plugin's `requirements.txt` by the tarball of a release's tag, which needs no git in the image:

```
romdex-retriever-kit @ https://github.com/Dextrd/romdex-retriever-kit/archive/refs/tags/v0.1.0.tar.gz
```

Then build the plugin around a `Retriever`:

```python
from pathlib import Path

from romdex_retriever import Candidate, FetchRequest, Job, Retriever, SearchRequest, error, fetched, share

retriever = Retriever({
    "id": "example.retrieval.folder",
    "name": "My folder",
    "version": "0.1.0",
    "description": "One sentence, shown when it's added.",
    "homepage": "https://github.com/…",
    "settingsSchema": {"type": "object", "properties": {"apiKey": {"type": "string", "title": "API key"}}},
    "access": {"network": ["example.org"], "files": ["staging (write)"]},
})


@retriever.validate_settings
def validate(settings):
    if not settings.get("apiKey"):
        raise error(400, "Fill in the API key.", "invalid-settings")


@retriever.on_health
def health(settings):
    return {"status": "healthy", "message": "Connected."}


@retriever.check("login", "Test login", "Logs in with the API key.")
def login(settings):
    return True, "Logged in."


@retriever.on_search
def search(request: SearchRequest) -> list[Candidate]:
    target = request.target  # target.dumps, target.game, target.platform, target.add_on…
    return [Candidate(candidate_id="…", name="Pixel Pond (USA)", source="My folder")]


@retriever.on_fetch
def fetch(request: FetchRequest, directory: Path):
    # This runs while Romdex waits: raise error(...) here to refuse the fetch.
    def work(job: Job):
        target = directory / "Pixel Pond (USA).gb"
        ...  # write it, setting job.progress and calling job.check() as it goes
        share(target)
        return [fetched(target, directory)]
    return work


app = retriever.app  # uvicorn app.main:app
```

The kit answers `/v1/manifest`, `/v1/health`, `/v1/checks/{id}`, `/v1/search`, `/v1/list`, `/v1/fetch`,
`GET /v1/fetch/{jobId}` and `DELETE /v1/fetch/{jobId}`:

- The manifest's `type`, `capabilities` and `checks` follow from what's registered: `search` with `on_search`, `list`
  with `on_list`, and `cancel` unless the `Retriever` is made with `cancel=False`. A manifest that sets them itself
  is refused. `contractVersion` is the kit's, 1.2, unless the manifest says another.
- `validate_settings` runs before health, search, list and fetch. An error it raises refuses the call; for health,
  it answers unhealthy with its message, as an error `on_health` raises does.
- Errors are the contract's `{"error": "…", "code": "…"}`: raise `error(status, message, code)` from any handler. A
  request the contract doesn't allow is a 400 with the code `invalid-request`; anything else a handler raises is a
  500 with its message.
- A search's candidates are cut to the request's `limit`. Handlers may return `Candidate`s or dicts in the wire's
  camelCase.
- A fetch's staging directory must be inside the staging volume. It's made once `on_fetch` has accepted the request.
  The work runs on a thread pool as a job; what it raises fails the job with its message, and `job.check()` raises
  once Romdex has cancelled it.

Helpers for the staging volume: `safe_name()` for a file name, `dump_folder()` for a dump of several files, such as a
disc, `share()` to make what's written readable and writable by the core and the igir worker, and `fetched()` for a
file as the fetch status lists it.

The environment variables `STAGING_ROOT` (default `/staging`) and `PARALLEL_FETCHES` (default `2`) set where staging
is and how many fetches run at once; `Retriever(staging_root=…, parallel_fetches=…)` overrides them.

## Developing it

```bash
pip install -e . -r requirements-dev.txt
python -m pytest
```

## Releasing it

Set `__version__` in `src/romdex_retriever/__init__.py`, move the changelog's notes under a heading for that version,
and push a tag such as `v0.1.0`. The release workflow checks that they agree, runs the tests and publishes a GitHub
release. Plugins then take it by changing the tag in their `requirements.txt`.

## Licence

MIT.
