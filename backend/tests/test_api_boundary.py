# 文件职责：覆盖桌面网页和本地媒体共用的 API 访问边界。
from pathlib import Path


def test_host_and_token_rules(client):
    assert client.get("/api/health", headers={"Host": "example.invalid"}).status_code == 403
    assert client.get("/api/health", headers={"Host": "[::1]extra"}).status_code == 403
    assert client.get("/api/health", headers={"Host": "[::1]:8743"}).status_code == 200
    assert client.get("/api/project", headers={"X-Flame-Token": "wrong"}).status_code == 401
    client.headers.pop("X-Flame-Token")
    assert client.get("/api/project?flame_token=test-token").status_code == 401
    assert client.post("/api/project/close?flame_token=test-token").status_code == 401


def test_media_query_token_keeps_byte_range_playback(client, project_dir, synthetic_video: Path):
    client.post("/api/project/create", json={"name": "媒体访问", "path": str(project_dir)}).raise_for_status()
    result = client.post("/api/media/import", json={"paths": [str(synthetic_video)]}).json()
    media_id = result["items"][0]["media"]["id"]
    stream_path = f"/api/media/{media_id}/stream"
    client.headers.pop("X-Flame-Token")
    assert client.get(stream_path).status_code == 401
    response = client.get(f"{stream_path}?flame_token=test-token", headers={"Range": "bytes=0-15"})
    assert response.status_code == 206
    assert response.headers["Content-Range"].startswith("bytes 0-15/")
    assert response.content == synthetic_video.read_bytes()[:16]


def test_spa_fallback_keeps_unknown_api_separate(client, monkeypatch, tmp_path):
    from app import main

    monkeypatch.setattr(main, "FRONTEND_DIST", tmp_path)
    (tmp_path / "index.html").write_text("<!-- FLAME_BOOT --><div id='root'></div>", encoding="utf-8")
    page = client.get("/workspace/example")
    assert page.status_code == 200
    assert "__FLAME_BOOT__" in page.text
    assert "no-store" in page.headers["Cache-Control"]
    missing = client.get("/api/unknown")
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"
