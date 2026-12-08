# 文件职责：覆盖项目生命周期、校验和最近项目记录。
"""Project lifecycle: create, persist, reopen, validate, guard rails."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from app.config import SCHEMA_VERSION
from app.main import create_app
from app.project_store import MANIFEST_NAME
from app.state import store


def _create(client, folder: Path, name: str = "阻燃电缆燃烧实验"):
    return client.post(
        "/api/project/create",
        json={"name": name, "path": str(folder), "description": "手交验收"},
    )


def test_create_writes_manifest_and_database(client, project_dir):
    res = _create(client, project_dir)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["name"] == "阻燃电缆燃烧实验"
    assert body["root_path"] == str(project_dir)
    assert body["media_count"] == 0

    manifest = json.loads((project_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["format"] == "flamesense-project"
    assert manifest["project_id"] == body["id"]

    for sub in ("media", "analysis", "cache", "reports", "logs"):
        assert (project_dir / sub).is_dir(), sub
    assert (project_dir / "project.db").is_file()


@pytest.mark.parametrize("future_source", ["manifest", "database"])
def test_open_rejects_future_project_before_writing(client, project_dir, future_source):
    assert _create(client, project_dir).status_code == 201
    manifest_path = project_dir / MANIFEST_NAME
    database_path = project_dir / "project.db"
    future = SCHEMA_VERSION + 1
    if future_source == "manifest":
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["schema_version"] = future
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        store.current().db.execute(f"PRAGMA user_version={future}")
    client.post("/api/project/close").raise_for_status()
    before = (manifest_path.read_bytes(), database_path.read_bytes())

    response = client.post("/api/project/open", json={"path": str(project_dir)})

    assert response.status_code == 409
    assert response.json()["code"] == "project_schema_too_new"
    assert client.get("/api/project").json() is None
    assert (manifest_path.read_bytes(), database_path.read_bytes()) == before


def test_project_survives_backend_restart(client, project_dir):
    created = _create(client, project_dir).json()
    client.post("/api/project/close")

    # Simulate a fresh backend process: new app instance, empty in-memory state.
    store.close()
    app2 = create_app()
    with TestClient(app2, base_url="http://127.0.0.1") as c2:
        c2.headers.update({"X-Flame-Token": "test-token"})
        assert c2.get("/api/project").json() is None
        opened = c2.post("/api/project/open", json={"path": str(project_dir)})
        assert opened.status_code == 200, opened.text
        assert opened.json()["id"] == created["id"]
        assert opened.json()["created_at"] == created["created_at"]
        recents = c2.get("/api/project/recent").json()
        assert any(r["path"] == str(project_dir) for r in recents)
    store.close()


def test_open_accepts_manifest_path(client, project_dir):
    _create(client, project_dir)
    res = client.post(
        "/api/project/open", json={"path": str(project_dir / MANIFEST_NAME)}
    )
    assert res.status_code == 200


def test_open_errors_are_explicit(client, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    res = client.post("/api/project/open", json={"path": str(empty)})
    assert res.status_code == 404
    assert res.json()["code"] == "manifest_missing"

    junk = tmp_path / "junk"
    junk.mkdir()
    (junk / MANIFEST_NAME).write_text("{not json", encoding="utf-8")
    res = client.post("/api/project/open", json={"path": str(junk)})
    assert res.status_code == 400
    assert res.json()["code"] == "manifest_invalid"


def test_refuses_non_empty_folder(client, tmp_path):
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "notes.txt").write_text("keep me", encoding="utf-8")
    res = _create(client, busy, "冲突项目")
    assert res.status_code == 409
    assert res.json()["code"] == "folder_not_empty"
    assert (busy / "notes.txt").read_text(encoding="utf-8") == "keep me"


def test_rename_project_updates_manifest(client, project_dir):
    _create(client, project_dir)
    res = client.patch("/api/project", json={"name": "改名后的项目", "description": "第二版"})
    assert res.status_code == 200
    assert res.json()["name"] == "改名后的项目"
    manifest = json.loads((project_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["name"] == "改名后的项目"
    assert manifest["description"] == "第二版"
    assert res.json()["updated_at"] >= res.json()["created_at"]


def test_validate_reports_missing_media(client, project_dir, synthetic_video, tmp_path):
    _create(client, project_dir)
    imported = client.post(
        "/api/media/import", json={"paths": [str(synthetic_video)]}
    ).json()
    assert imported["imported"] == 1

    moved = tmp_path / "moved-away.mp4"
    synthetic_video.replace(moved)
    try:
        report = client.get("/api/project/validate").json()
        assert report["ok"] is False
        assert report["media_missing"] == 1
        codes = [i["code"] for i in report["issues"]]
        assert "media_missing" in codes
        listed = client.get("/api/media").json()
        assert listed[0]["status"] == "missing"
        assert listed[0]["file_exists"] is False
    finally:
        moved.replace(synthetic_video)


def test_api_requires_token(project_dir):
    store.close()
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/api/project").status_code == 401
        assert c.get("/api/health").status_code == 200
        bad_host = c.get("/api/health", headers={"Host": "evil.example.com"})
        assert bad_host.status_code == 403
    store.close()


def test_suggest_path_sanitises_name(client):
    res = client.get("/api/project/suggest-path", params={"name": "a/b:c*实验"})
    assert res.status_code == 200
    suggested = Path(res.json()["path"])
    assert suggested.name == "abc实验"


def test_create_rejects_file_path(client, tmp_path):
    target = tmp_path / "existing.txt"
    target.write_text("preserve", encoding="utf-8")
    response = _create(client, target)
    assert response.status_code == 400
    assert response.json()["code"] == "not_a_directory"
    assert target.read_text(encoding="utf-8") == "preserve"


@pytest.mark.parametrize("payload", [None, [], "manifest", 42,
    {"format": "flamesense-project", "project_id": ["bad"]},
    {"format": "flamesense-project", "project_id": "id", "name": {}},
    {"format": "flamesense-project", "project_id": "id", "created_at": None},
])
def test_open_rejects_invalid_manifest_structure(client, tmp_path, payload):
    folder = tmp_path / "invalid-project"
    folder.mkdir()
    (folder / MANIFEST_NAME).write_text(json.dumps(payload), encoding="utf-8")
    response = client.post("/api/project/open", json={"path": str(folder)})
    assert response.status_code == 400
    assert response.json()["code"] == "manifest_invalid"
    assert not (folder / "project.db").exists()


def test_open_rejects_invalid_manifest_encoding(client, tmp_path):
    (tmp_path / MANIFEST_NAME).write_bytes(b"\xff\xfe\x00")
    response = client.post("/api/project/open", json={"path": str(tmp_path)})
    assert response.status_code == 400
    assert response.json()["code"] == "manifest_invalid"


def test_recent_skips_corrupt_entries(client, tmp_path, monkeypatch):
    history = tmp_path / "recent.json"
    monkeypatch.setattr(store, "_recent_path", history)
    valid = {"id": "valid", "name": "project", "path": str(tmp_path / "project"),
             "opened_at": "2026-10-22T00:00:00Z"}
    history.write_text(json.dumps([None, [], {}, {"path": []},
        {"path": "bad", "name": None}, {"path": "\x00"}, valid]), encoding="utf-8")
    response = client.get("/api/project/recent")
    assert response.status_code == 200
    assert [entry["id"] for entry in response.json()] == ["valid"]
    # Updating history must also work after reading partially corrupt data.
    response = _create(client, tmp_path / "new-project")
    assert response.status_code == 201
    assert len(client.get("/api/project/recent").json()) == 2


def test_host_guard_rejects_test_hostname(client):
    assert client.get("/api/health", headers={"Host": "testserver"}).status_code == 403


def test_static_fallback_rejects_sibling_directory(client, tmp_path, monkeypatch):
    import app.main as main_module

    dist = tmp_path / "dist"
    sibling = tmp_path / "dist-private"
    dist.mkdir()
    sibling.mkdir()
    (dist / "index.html").write_text("<html>safe</html>", encoding="utf-8")
    (sibling / "secret.txt").write_text("private-value", encoding="utf-8")
    monkeypatch.setattr(main_module, "FRONTEND_DIST", dist)
    response = client.get("/%2e%2e/dist-private/secret.txt")
    assert response.status_code == 200
    assert response.text == "<html>safe</html>"


def test_internal_errors_do_not_expose_exception_details(monkeypatch):
    app = create_app()

    def fail(*args, **kwargs):
        raise RuntimeError("private-diagnostic-value")

    monkeypatch.setattr(store, "recent", fail)
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        response = client.get("/api/project/recent", headers={"X-Flame-Token": "test-token"})
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert "private-diagnostic-value" not in response.text


def test_logs_preserve_tail_and_line_limits(client, tmp_path, monkeypatch):
    import app.api.system as system_module

    monkeypatch.setattr(system_module, "USER_HOME", tmp_path)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    text = "\r\n".join(f"line {index}" for index in range(30)) + "\r\n"
    (log_dir / "app.log").write_bytes(text.encode("utf-8"))
    response = client.get("/api/system/logs", params={"lines": 10})
    assert response.status_code == 200
    assert response.json()["files"][0]["tail"] == "\n".join(text.splitlines()[-10:])


def test_database_closes_connection_when_setup_fails(tmp_path, monkeypatch):
    import app.db as db_module

    class BrokenConnection:
        row_factory = None
        closed = False

        def execute(self, sql):
            raise RuntimeError("setup failed")

        def rollback(self):
            pass

        def close(self):
            self.closed = True

    connection = BrokenConnection()
    monkeypatch.setattr(db_module.sqlite3, "connect", lambda *args, **kwargs: connection)
    with pytest.raises(RuntimeError, match="setup failed"):
        with db_module.Database(tmp_path / "project.db").connect():
            pytest.fail("connection setup should fail before yielding")
    assert connection.closed
