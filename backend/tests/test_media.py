# 文件职责：验证素材登记、元数据、分组、文件重新关联和读取。
"""Media metadata, import behaviour, streaming and library grouping."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def _new_project(client, folder: Path) -> dict:
    res = client.post(
        "/api/project/create",
        json={"name": "视频素材测试", "path": str(folder), "description": ""},
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_import_reads_real_metadata(client, project_dir, synthetic_video):
    _new_project(client, project_dir)
    res = client.post("/api/media/import", json={"paths": [str(synthetic_video)]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["imported"] == 1 and body["failed"] == 0 and body["duplicates"] == 0

    media = body["items"][0]["media"]
    assert media["width"] == 320
    assert media["height"] == 240
    assert media["fps"] == pytest.approx(15.0, abs=0.2)
    assert media["duration_s"] == pytest.approx(3.0, abs=0.35)
    assert media["container"] == "mp4"
    assert media["status"] == "online"
    assert media["file_exists"] is True
    assert media["frame_count"] and media["frame_count"] > 30

    listed = client.get("/api/media").json()
    assert len(listed) == 1
    assert listed[0]["id"] == media["id"]


def test_duplicate_import_is_reported_not_silently_added(client, project_dir, synthetic_video):
    _new_project(client, project_dir)
    first = client.post("/api/media/import", json={"paths": [str(synthetic_video)]}).json()
    assert first["imported"] == 1
    second = client.post("/api/media/import", json={"paths": [str(synthetic_video)]}).json()
    assert second["imported"] == 0
    assert second["duplicates"] == 1
    assert second["items"][0]["duplicate"] is True
    assert len(client.get("/api/media").json()) == 1


def test_broken_video_is_rejected_with_reason(client, project_dir, tmp_path):
    _new_project(client, project_dir)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video at all" * 100)
    res = client.post("/api/media/import", json={"paths": [str(broken)]})
    assert res.status_code == 200
    body = res.json()
    assert body["imported"] == 0 and body["failed"] == 1
    assert body["items"][0]["ok"] is False
    assert body["items"][0]["error"]
    assert client.get("/api/media").json() == []


def test_unsupported_extension_is_rejected(client, project_dir, tmp_path):
    _new_project(client, project_dir)
    text_file = tmp_path / "notes.txt"
    text_file.write_text("hello", encoding="utf-8")
    body = client.post("/api/media/import", json={"paths": [str(text_file)]}).json()
    assert body["failed"] == 1
    assert "不支持" in body["items"][0]["error"]


def test_stream_supports_byte_ranges(client, project_dir, synthetic_video):
    _new_project(client, project_dir)
    imported = client.post("/api/media/import", json={"paths": [str(synthetic_video)]}).json()
    media_id = imported["items"][0]["media"]["id"]

    full = client.get(f"/api/media/{media_id}/stream")
    assert full.status_code == 200
    assert full.headers["accept-ranges"] == "bytes"
    assert int(full.headers["content-length"]) == synthetic_video.stat().st_size

    part = client.get(f"/api/media/{media_id}/stream", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206
    assert len(part.content) == 100
    assert part.headers["content-range"] == f"bytes 0-99/{synthetic_video.stat().st_size}"
    with open(synthetic_video, "rb") as fh:
        assert part.content == fh.read(100)

    tail = client.get(f"/api/media/{media_id}/stream", headers={"Range": "bytes=-64"})
    assert tail.status_code == 206
    with open(synthetic_video, "rb") as fh:
        data = fh.read()
    assert tail.content == data[-64:]

    invalid = client.get(f"/api/media/{media_id}/stream", headers={"Range": "bytes=abc"})
    assert invalid.status_code == 416


def test_thumbnail_is_a_real_jpeg(client, project_dir, synthetic_video):
    _new_project(client, project_dir)
    imported = client.post("/api/media/import", json={"paths": [str(synthetic_video)]}).json()
    media_id = imported["items"][0]["media"]["id"]
    res = client.get(f"/api/media/{media_id}/thumbnail", params={"time": 1.0, "width": 160})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("image/jpeg")
    assert res.content[:2] == b"\xff\xd8"
    cached = client.get(f"/api/media/{media_id}/thumbnail", params={"time": 1.0, "width": 160})
    assert cached.content == res.content


def test_relink_and_delete(client, project_dir, synthetic_video, tmp_path):
    _new_project(client, project_dir)
    imported = client.post("/api/media/import", json={"paths": [str(synthetic_video)]}).json()
    media_id = imported["items"][0]["media"]["id"]

    moved = tmp_path / "moved.mp4"
    synthetic_video.replace(moved)
    try:
        assert client.get("/api/media").json()[0]["status"] == "missing"
        relinked = client.post(
            f"/api/media/{media_id}/relink", json={"path": str(moved)}
        )
        assert relinked.status_code == 200, relinked.text
        assert relinked.json()["status"] == "online"
        assert relinked.json()["file_path"] == str(moved)
    finally:
        moved.replace(synthetic_video)

    assert client.delete(f"/api/media/{media_id}").status_code == 200
    assert client.get("/api/media").json() == []


def test_groups_conditions_and_assignment(client, project_dir, synthetic_video):
    _new_project(client, project_dir)
    group = client.post("/api/groups", json={"name": "1.5 mm² 电缆"}).json()
    condition = client.post(
        "/api/conditions",
        json={"group_id": group["id"], "name": "30° 倾角", "params_json": '{"angle": 30}'},
    ).json()
    assert condition["group_id"] == group["id"]

    imported = client.post(
        "/api/media/import",
        json={"paths": [str(synthetic_video)], "group_id": group["id"], "condition_id": condition["id"]},
    ).json()
    media = imported["items"][0]["media"]
    assert media["group_id"] == group["id"]
    assert media["condition_id"] == condition["id"]

    tree = client.get("/api/project/tree").json()
    assert tree["media_total"] == 1
    assert tree["groups"][0]["conditions"][0]["media_count"] == 1
    assert tree["groups"][0]["media_count"] == 1

    renamed = client.patch(f"/api/media/{media['id']}", json={"display_name": "工况 A 主视频"})
    assert renamed.json()["display_name"] == "工况 A 主视频"

    # Deleting the group clears the assignment but keeps the media row.
    assert client.delete(f"/api/groups/{group['id']}").status_code == 200
    remaining = client.get("/api/media").json()
    assert len(remaining) == 1
    assert remaining[0]["group_id"] is None
    assert remaining[0]["condition_id"] is None


def test_real_experiment_video_metadata(client, project_dir, experiment_video):
    """Acceptance: a genuine 阻燃电缆 clip must probe correctly."""
    _new_project(client, project_dir)
    body = client.post("/api/media/import", json={"paths": [str(experiment_video)]}).json()
    assert body["imported"] == 1, body
    media = body["items"][0]["media"]
    assert media["width"] and media["width"] >= 320
    assert media["height"] and media["height"] >= 240
    assert media["duration_s"] and media["duration_s"] > 5
    assert media["fps"] and 10 <= media["fps"] <= 120
    assert media["codec"]
    assert media["size_bytes"] > 0
