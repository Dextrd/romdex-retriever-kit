"""The Romdex retrieval contract (version 1.2) as wire models, and the contract's error body.

Bodies are JSON with camelCase names. Every field a later version added is optional, so a plugin can use these models
whatever version it declares, and a request from an older Romdex, which sends none of them, still reads. See
docs/guide/writing-a-retriever-plugin.md in the Romdex repository for what each field means.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

CONTRACT_VERSION = "1.2"


class Model(BaseModel):
    """camelCase on the wire, snake_case in Python; fields the contract adds later are ignored until they're modelled."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


class TargetFile(Model):
    """One file of a dump, with the checksums its DAT gives, as lowercase hex."""

    name: str
    size: int
    crc32: str | None = None
    md5: str | None = None
    sha1: str | None = None


class TargetDump(Model):
    """One dump of the game, as a verifier's DAT lists it, such as `Game (USA) (Rev 1)`."""

    name: str
    regions: list[str] = []
    serial: str | None = None
    files: list[TargetFile] = []


class TargetGame(Model):
    """The game as Romdex's catalogue of games has it (1.1)."""

    name: str
    other_names: list[str] = []
    ids: dict[str, str] = {}


class TargetPlatform(Model):
    """The platform wanted, such as `PS2` and `PlayStation 2` (1.1)."""

    short: str
    name: str


class TargetRelease(Model):
    """A region the game came out in, as DATs name regions, with its date as yyyy-MM-dd if known (1.1)."""

    region: str
    date: str | None = None


class TargetAddOn(Model):
    """What part of a game the target is, when it's an update or DLC rather than the game itself (1.2).

    An offer's name has to have one of `title_ids`, and for an update its `version`, or Romdex passes over it.
    """

    kind: str
    game: str
    version: str | None = None
    title_ids: list[str] = []
    files: list[TargetFile] = []


class Target(Model):
    """The game Romdex wants a copy of. `dumps` may be empty, when no verifier lists it: search by its name then."""

    system: str
    title: str
    dumps: list[TargetDump] = []
    dump_name: str | None = None
    game: TargetGame | None = None
    platform: TargetPlatform | None = None
    releases: list[TargetRelease] | None = None
    formats: list[str] | None = None
    verified_only: bool = False
    add_on: TargetAddOn | None = None


class Candidate(Model):
    """Something the plugin could fetch. Only `candidate_id`, `name` and `source` are needed.

    `candidate_id` comes back unchanged to fetch, so it carries everything the fetch needs.
    """

    candidate_id: str
    name: str
    source: str
    dump_name: str | None = None
    url: str | None = None
    format: str | None = None
    size: int | None = None
    verified: bool | None = None
    score: float | None = None
    notes: str | None = None
    region: str | None = None
    formats: list[str] | None = None


class HealthRequest(Model):
    """Body of `POST /v1/health` and `POST /v1/checks/{id}`."""

    settings: dict[str, Any] = {}


class SearchRequest(Model):
    """Body of `POST /v1/search`."""

    settings: dict[str, Any] = {}
    target: Target
    limit: int = 10


class ListRequest(Model):
    """Body of `POST /v1/list`."""

    settings: dict[str, Any] = {}


class FetchRequest(Model):
    """Body of `POST /v1/fetch`. `target` is None for a candidate from `/v1/list`."""

    settings: dict[str, Any] = {}
    job_id: str
    target: Target | None = None
    candidate: Candidate
    staging_directory: str


def dump(model: BaseModel | list[BaseModel]) -> Any:
    """The wire form: camelCase, nulls left out."""
    if isinstance(model, list):
        return [dump(m) for m in model]
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


def error(status: int, message: str, code: str | None = None) -> HTTPException:
    """An error as the contract has it: `{"error": message, "code": code}` with a 4xx or 5xx status.

    The message is shown to people, so say what's wrong in words. Raise it from any handler.
    """
    return HTTPException(status, {"error": message, **({"code": code} if code else {})})


def message(e: HTTPException) -> str:
    """The words of an error made by `error`, or of any other HTTPException."""
    return e.detail["error"] if isinstance(e.detail, dict) and "error" in e.detail else str(e.detail)
