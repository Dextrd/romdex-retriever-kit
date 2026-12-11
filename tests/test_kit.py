"""The kit, through a small plugin built on it, as Romdex calls it."""

from __future__ import annotations

import os
import stat
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from romdex_retriever import (CONTRACT_VERSION, Candidate, FetchRequest, Job, Jobs, Retriever, SearchRequest,
                              dump_folder, error, fetched, safe_name, share, staging_path)

MANIFEST = {
    "id": "test.retrieval.example",
    "name": "Example",
    "version": "0.1.0",
    "description": "A plugin for the kit's tests.",
    "settingsSchema": {"type": "object", "properties": {"folder": {"type": "string"}}},
    "access": {"network": [], "files": ["staging (write)"]},
}

TARGET = {
    "system": "Nintendo - Game Boy",
    "title": "Pixel Pond",
    "dumps": [{"name": "Pixel Pond (USA)", "regions": ["USA"],
               "files": [{"name": "Pixel Pond (USA).gb", "size": 4, "crc32": "deadbeef"}]}],
    "game": {"name": "Pixel Pond", "otherNames": ["ピクセルポンド"], "ids": {"igdb": "12345"}},
    "platform": {"short": "GB", "name": "Game Boy"},
    "releases": [{"region": "USA", "date": "1990-04-01"}, {"region": "Japan"}],
    "formats": ["gb"],
    "verifiedOnly": True,
    "addOn": {"kind": "Update", "game": "Pixel Pond", "version": "v65536", "titleIds": ["0100AAAA00000800"], "files": []},
    "somethingNewer": "ignored",
}


def wait(client: TestClient, job_id: str, states=("completed", "failed", "cancelled")) -> dict:
    for _ in range(200):
        body = client.get(f"/v1/fetch/{job_id}").json()
        if body["state"] in states:
            return body
        time.sleep(0.01)
    raise AssertionError(f"the job is still {body['state']}")


@pytest.fixture
def staging(tmp_path: Path) -> Path:
    root = tmp_path / "staging"
    root.mkdir()
    return root


@pytest.fixture
def plugin(staging: Path):
    """A plugin that searches and lists, with a check, needing a folder in its settings."""
    retriever = Retriever(MANIFEST, staging_root=staging, parallel_fetches=2)
    seen: dict = {"fetches": 0}
    release = threading.Event()

    @retriever.validate_settings
    def validate(settings):
        if not settings.get("folder"):
            raise error(400, "Fill in the folder.", "invalid-settings")

    @retriever.on_health
    def health(settings):
        return {"status": "healthy", "message": f"Looking in {settings['folder']}"}

    @retriever.check("ping", "Ping", "Says hello.")
    def ping(settings):
        if settings.get("broken"):
            raise error(502, "It's broken.")
        return True, "Hello."

    @retriever.on_search
    def search(request: SearchRequest):
        seen["target"] = request.target
        return [
            Candidate(candidate_id="a", name="Pixel Pond (USA)", source="Example", verified=True, score=1,
                      region="USA", formats=["gb"]),
            {"candidateId": "b", "name": "Pixel Pond (Japan)", "source": "Example"},
            Candidate(candidate_id="c", name="Pixel Pond (Europe)", source="Example"),
        ]

    @retriever.on_list
    def listed(request):
        return [Candidate(candidate_id="dropped", name="Dropped.gb", source="Inbox")]

    @retriever.on_fetch
    def fetch(request: FetchRequest, directory: Path):
        seen["fetches"] += 1
        chosen = request.candidate.candidate_id
        if chosen == "refused":
            raise error(400, "Not a candidate of mine.", "invalid-candidate")

        def work(job: Job):
            if chosen == "fails":
                raise RuntimeError("The source went away.")
            if chosen == "slow":
                while not release.wait(0.01):
                    job.check()
            folder = dump_folder(directory, "Pixel Pond (USA)")
            written = []
            for name in ("Track 1.bin", "Pixel Pond (USA).cue"):
                path = folder / name
                path.write_bytes(b"data")
                share(path)
                written.append(fetched(path, directory))
            job.progress = 0.5
            return written
        return work

    with TestClient(retriever.app, raise_server_exceptions=False) as client:
        yield client, retriever, seen, release
    release.set()


SETTINGS = {"folder": "/inbox"}


def test_manifest_is_derived_from_what_is_registered(plugin):
    client, *_ = plugin
    body = client.get("/v1/manifest").json()
    assert body["type"] == "retrieval"
    assert body["contractVersion"] == CONTRACT_VERSION == "1.2"
    assert body["capabilities"] == ["search", "list", "cancel"]
    assert body["checks"] == [{"id": "ping", "title": "Ping", "description": "Says hello."}]
    assert body["settingsSchema"] == MANIFEST["settingsSchema"]
    assert body["id"] == MANIFEST["id"]


def test_manifest_can_declare_an_older_contract_and_no_cancel(staging):
    retriever = Retriever({**MANIFEST, "contractVersion": "1.0"}, staging_root=staging, cancel=False)
    retriever.on_list(lambda request: [])
    retriever.on_fetch(lambda request, directory: (lambda job: []))
    client = TestClient(retriever.app)
    body = client.get("/v1/manifest").json()
    assert body["contractVersion"] == "1.0"
    assert body["capabilities"] == ["list"]
    assert "checks" not in body
    assert client.delete("/v1/fetch/x").status_code == 405


@pytest.mark.parametrize("key", ["capabilities", "type", "checks"])
def test_manifest_refuses_what_the_kit_sets(key):
    with pytest.raises(ValueError, match=key):
        Retriever({**MANIFEST, key: []})


def test_manifest_needs_its_basics():
    with pytest.raises(ValueError, match="description"):
        Retriever({k: v for k, v in MANIFEST.items() if k != "description"})


def test_searching_without_fetching_is_a_mistake(staging):
    retriever = Retriever(MANIFEST, staging_root=staging)
    retriever.on_search(lambda request: [])
    response = TestClient(retriever.app, raise_server_exceptions=False).get("/v1/manifest")
    assert response.status_code == 500
    assert "no fetch" in response.json()["error"]


def test_health(plugin):
    client, *_ = plugin
    assert client.post("/v1/health", json={"settings": SETTINGS}).json() == {
        "status": "healthy", "message": "Looking in /inbox"}
    assert client.post("/v1/health", json={"settings": {}}).json() == {
        "status": "unhealthy", "message": "Fill in the folder."}


def test_health_without_a_handler(staging):
    client = TestClient(Retriever(MANIFEST, staging_root=staging).app)
    assert client.post("/v1/health", json={"settings": {}}).json()["status"] == "healthy"


def test_checks(plugin):
    client, *_ = plugin
    assert client.post("/v1/checks/ping", json={"settings": {}}).json() == {"passed": True, "message": "Hello."}
    assert client.post("/v1/checks/ping", json={"settings": {"broken": True}}).json() == {
        "passed": False, "message": "It's broken."}
    missing = client.post("/v1/checks/nope", json={"settings": {}})
    assert missing.status_code == 404
    assert missing.json() == {"error": "This plugin has no check called nope.", "code": "unknown-check"}


def test_search_reads_every_field_of_the_target(plugin):
    client, _, seen, _ = plugin
    response = client.post("/v1/search", json={"settings": SETTINGS, "target": TARGET, "limit": 10})
    assert response.status_code == 200
    target = seen["target"]
    assert target.game.other_names == ["ピクセルポンド"]
    assert target.platform.short == "GB"
    assert [r.region for r in target.releases] == ["USA", "Japan"]
    assert target.verified_only is True
    assert target.add_on.title_ids == ["0100AAAA00000800"]
    assert target.dumps[0].files[0].crc32 == "deadbeef"


def test_a_target_from_an_older_romdex_still_reads(plugin):
    client, _, seen, _ = plugin
    old = {"system": "Nintendo - Game Boy", "title": "Pixel Pond", "dumps": []}
    assert client.post("/v1/search", json={"settings": SETTINGS, "target": old}).status_code == 200
    assert seen["target"].game is None and seen["target"].verified_only is False


def test_search_answers_in_camel_case_without_nulls(plugin):
    client, *_ = plugin
    candidates = client.post("/v1/search", json={"settings": SETTINGS, "target": TARGET}).json()["candidates"]
    assert candidates[0] == {"candidateId": "a", "name": "Pixel Pond (USA)", "source": "Example", "verified": True,
                             "score": 1.0, "region": "USA", "formats": ["gb"]}
    assert candidates[1] == {"candidateId": "b", "name": "Pixel Pond (Japan)", "source": "Example"}


def test_search_keeps_to_the_limit(plugin):
    client, *_ = plugin
    body = client.post("/v1/search", json={"settings": SETTINGS, "target": TARGET, "limit": 2}).json()
    assert [c["candidateId"] for c in body["candidates"]] == ["a", "b"]


def test_settings_that_will_not_do_are_refused(plugin):
    client, *_ = plugin
    response = client.post("/v1/search", json={"settings": {}, "target": TARGET})
    assert response.status_code == 400
    assert response.json() == {"error": "Fill in the folder.", "code": "invalid-settings"}


def test_a_request_the_contract_does_not_allow(plugin):
    client, *_ = plugin
    response = client.post("/v1/search", json={"settings": SETTINGS})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "invalid-request"
    assert "target" in body["error"]


def test_what_a_plugin_does_not_do(staging):
    client = TestClient(Retriever(MANIFEST, staging_root=staging).app)
    for path, body in (("/v1/search", {"target": TARGET}), ("/v1/list", {}),
                       ("/v1/fetch", {"jobId": "j", "candidate": {"candidateId": "a", "name": "a", "source": "s"},
                                      "stagingDirectory": "j"})):
        response = client.post(path, json=body)
        assert response.status_code == 404
        assert response.json()["code"] == "unsupported"


def test_list(plugin):
    client, *_ = plugin
    assert client.post("/v1/list", json={"settings": SETTINGS}).json() == {
        "candidates": [{"candidateId": "dropped", "name": "Dropped.gb", "source": "Inbox"}]}


def fetch_body(job_id: str, candidate: str, directory: str | None = None) -> dict:
    return {"settings": SETTINGS, "jobId": job_id, "target": TARGET, "stagingDirectory": directory or job_id,
            "candidate": {"candidateId": candidate, "name": "Pixel Pond (USA)", "source": "Example"}}


def test_fetch_writes_into_staging(plugin, staging):
    client, *_ = plugin
    response = client.post("/v1/fetch", json=fetch_body("job-1", "a", "requests/job-1"))
    assert response.status_code == 202
    assert response.json()["jobId"] == "job-1"
    body = wait(client, "job-1")
    assert body == {"jobId": "job-1", "state": "completed", "progress": 1, "files": [
        {"path": "Pixel Pond (USA)/Track 1.bin", "size": 4},
        {"path": "Pixel Pond (USA)/Pixel Pond (USA).cue", "size": 4}]}
    folder = staging / "requests" / "job-1" / "Pixel Pond (USA)"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o777
    assert stat.S_IMODE((folder / "Track 1.bin").stat().st_mode) == 0o666


def test_fetch_asked_again_is_the_same_job(plugin):
    client, _, seen, _ = plugin
    client.post("/v1/fetch", json=fetch_body("job-2", "a"))
    again = client.post("/v1/fetch", json=fetch_body("job-2", "a"))
    assert again.status_code == 202
    assert seen["fetches"] == 1
    wait(client, "job-2")


def test_fetch_refuses_a_staging_directory_outside_staging(plugin, staging):
    client, *_ = plugin
    response = client.post("/v1/fetch", json=fetch_body("job-3", "a", "../elsewhere"))
    assert response.status_code == 400
    assert response.json()["code"] == "invalid-staging-directory"
    assert not (staging.parent / "elsewhere").exists()


def test_a_refused_fetch_makes_no_directory_and_no_job(plugin, staging):
    client, *_ = plugin
    response = client.post("/v1/fetch", json=fetch_body("job-4", "refused"))
    assert response.status_code == 400
    assert response.json() == {"error": "Not a candidate of mine.", "code": "invalid-candidate"}
    assert not (staging / "job-4").exists()
    assert client.get("/v1/fetch/job-4").status_code == 404


def test_a_fetch_that_fails_says_why(plugin):
    client, *_ = plugin
    client.post("/v1/fetch", json=fetch_body("job-5", "fails"))
    assert wait(client, "job-5") == {"jobId": "job-5", "state": "failed", "error": "The source went away."}


def test_cancel(plugin):
    client, retriever, *_ = plugin
    client.post("/v1/fetch", json=fetch_body("job-6", "slow"))
    wait(client, "job-6", states=("running",))
    assert retriever.jobs.running() == {"job-6"}
    assert client.delete("/v1/fetch/job-6").status_code == 204
    assert wait(client, "job-6")["state"] == "cancelled"
    assert retriever.jobs.running() == set()


def test_unknown_jobs(plugin):
    client, *_ = plugin
    for response in (client.get("/v1/fetch/nope"), client.delete("/v1/fetch/nope")):
        assert response.status_code == 404
        assert response.json() == {"error": "No such job; the plugin may have restarted.", "code": "unknown-job"}


def test_an_unexpected_error_keeps_the_contract_shape(staging):
    retriever = Retriever(MANIFEST, staging_root=staging)

    @retriever.on_list
    def broken(request):
        raise RuntimeError("The disk fell off.")

    retriever.on_fetch(lambda request, directory: (lambda job: []))
    response = TestClient(retriever.app, raise_server_exceptions=False).post("/v1/list", json={})
    assert response.status_code == 500
    assert response.json() == {"error": "The disk fell off."}


def test_settings_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("STAGING_ROOT", str(tmp_path))
    monkeypatch.setenv("PARALLEL_FETCHES", "3")
    retriever = Retriever(MANIFEST)
    assert retriever.staging_root == tmp_path
    assert retriever.jobs._pool._max_workers == 3


def test_staging_path(tmp_path):
    assert staging_path(tmp_path, "a/b") == (tmp_path / "a" / "b").resolve()
    assert not (tmp_path / "a").exists()
    for bad in ("", ".", "..", "../x", "a/../../x", "/etc"):
        with pytest.raises(Exception) as e:
            staging_path(tmp_path, bad)
        assert e.value.status_code == 400


def test_safe_name():
    assert safe_name("Pixel Pond (USA)") == "Pixel Pond (USA)"
    assert safe_name('a/b\\c:d*e?f"g<h>i|j\x01') == "a_b_c_d_e_f_g_h_i_j_"
    assert safe_name("  ") == "file"
    assert safe_name("..") == "__"
    assert safe_name(".") == "_"


def test_dump_folder_stays_in_the_directory(tmp_path):
    folder = dump_folder(tmp_path, "../escape")
    assert folder.parent == tmp_path
    assert folder.name == ".._escape"
    assert dump_folder(tmp_path, "..").parent == tmp_path


def test_share_a_folder(tmp_path):
    (tmp_path / "game" / "sub").mkdir(parents=True)
    (tmp_path / "game" / "sub" / "file").write_bytes(b"x")
    os.chmod(tmp_path / "game" / "sub" / "file", 0o600)
    share(tmp_path / "game")
    assert stat.S_IMODE((tmp_path / "game" / "sub").stat().st_mode) == 0o777
    assert stat.S_IMODE((tmp_path / "game" / "sub" / "file").stat().st_mode) == 0o666


def test_jobs_are_forgotten_once_old():
    jobs = Jobs(1, keep_seconds=0)
    jobs.start("old", lambda job: [])
    for _ in range(100):
        if jobs.get("old").finished_at:
            break
        time.sleep(0.01)
    jobs.start("new", lambda job: [])
    assert jobs.get("old") is None
