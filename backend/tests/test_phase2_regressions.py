# 文件职责：覆盖阶段二素材管理及播放器相关的既有回归场景。
"""Stage-two regressions for real media, library consistency and proxy cleanup."""

from pathlib import Path
import os
import shutil
import threading

import pytest

from app.state import store, proxy_manager


def setup_media(client, folder, video):
    assert client.post("/api/project/create", json={"name": "阶段二回归", "path": str(folder)}).status_code == 201
    result = client.post("/api/media/import", json={"paths": [str(video)]})
    assert result.status_code == 200
    return result.json()["items"][0]["media"]


def make_group(client, name):
    return client.post("/api/groups", json={"name": name}).json()["id"]


def make_condition(client, group):
    return client.post("/api/conditions", json={"name": "工况", "group_id": group}).json()["id"]


def test_group_change_clears_old_condition(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    group_a, group_b = make_group(client, "A"), make_group(client, "B")
    condition = make_condition(client, group_a)
    url = f"/api/media/{media['id']}"
    assert client.patch(url, json={"group_id": group_a, "condition_id": condition}).status_code == 200
    changed = client.patch(url, json={"group_id": group_b}).json()
    assert changed["group_id"] == group_b
    assert changed["condition_id"] is None
    assert client.patch(url, json={"group_id": group_a, "condition_id": condition}).status_code == 200
    cleared = client.patch(url, json={"clear_group": True}).json()
    assert cleared["group_id"] is None and cleared["condition_id"] is None


def test_cross_group_condition_is_rejected(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    group_a, group_b = make_group(client, "A"), make_group(client, "B")
    condition = make_condition(client, group_a)
    response = client.patch(f"/api/media/{media['id']}", json={"group_id": group_b, "condition_id": condition})
    assert response.status_code == 400
    response = client.post("/api/media/import", json={"paths": [str(synthetic_video)], "group_id": group_b, "condition_id": condition})
    assert response.status_code == 400


def test_condition_only_assignment_sets_parent_group(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    group = make_group(client, "A")
    condition = make_condition(client, group)
    assigned = client.patch(f"/api/media/{media['id']}", json={"condition_id": condition}).json()
    assert assigned["group_id"] == group and assigned["condition_id"] == condition


def test_copy_name_collision_keeps_each_source(client, project_dir, synthetic_video, tmp_path):
    client.post("/api/project/create", json={"name": "copy", "path": str(project_dir)})
    sources = []
    for index in range(3):
        folder = tmp_path / f"source-{index}"
        folder.mkdir()
        path = folder / "same.mp4"
        shutil.copy2(synthetic_video, path)
        # Trailing bytes keep the MP4 decodable while distinguishing source content.
        with path.open("ab") as stream:
            stream.write(bytes([index]) * (index + 1))
        os.utime(path, (1000000000, 1000000000))
        sources.append(path)
    response = client.post("/api/media/import", json={"paths": list(map(str, sources)), "copy_into_project": True})
    assert response.status_code == 200
    result = response.json()
    assert result["imported"] == 3
    outputs = [Path(item["media"]["file_path"]) for item in result["items"]]
    assert len(set(outputs)) == 3
    for source, output in zip(sources, outputs):
        assert source.read_bytes() == output.read_bytes()


def test_bad_path_does_not_abort_batch(client, project_dir, synthetic_video):
    client.post("/api/project/create", json={"name": "batch", "path": str(project_dir)})
    response = client.post("/api/media/import", json={"paths": ["bad\x00.mp4", str(synthetic_video)]})
    assert response.status_code == 200
    assert response.json()["failed"] == 1 and response.json()["imported"] == 1


def test_relink_invalidates_old_cache(client, project_dir, synthetic_video, tmp_path):
    media = setup_media(client, project_dir, synthetic_video)
    mid = media["id"]
    assert client.get(f"/api/media/{mid}/thumbnail").status_code == 200
    proxy = proxy_manager(store.current()).proxy_path(mid)
    proxy.write_bytes(b"stale-proxy")
    replacement = tmp_path / "replacement.mp4"
    shutil.copy2(synthetic_video, replacement)
    response = client.post(f"/api/media/{mid}/relink", json={"path": str(replacement)})
    assert response.status_code == 200
    assert not proxy.exists()
    assert not (project_dir / "cache" / "thumbnails" / mid).exists()
    assert synthetic_video.is_file() and replacement.is_file()


def test_reprobe_refreshes_file_identity_and_cache(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    mid = media["id"]
    assert client.get(f"/api/media/{mid}/thumbnail").status_code == 200
    with synthetic_video.open("ab") as stream:
        stream.write(b"changed")
    response = client.post(f"/api/media/{mid}/reprobe")
    assert response.status_code == 200
    assert response.json()["size_bytes"] == synthetic_video.stat().st_size
    assert not (project_dir / "cache" / "thumbnails" / mid).exists()


@pytest.mark.parametrize("header", ["bytes=-", "bytes=", "bytes=0", "bytes=0-1,3-4", "bytes=1--2"])
def test_malformed_ranges_are_rejected(client, project_dir, synthetic_video, header):
    media = setup_media(client, project_dir, synthetic_video)
    response = client.get(f"/api/media/{media['id']}/stream", headers={"Range": header})
    assert response.status_code == 416


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_thumbnail_rejects_nonfinite_time(client, project_dir, synthetic_video, value):
    media = setup_media(client, project_dir, synthetic_video)
    response = client.get(f"/api/media/{media['id']}/thumbnail", params={"time": value})
    assert response.status_code == 422


def test_proxy_manager_survives_reopen(client, project_dir, synthetic_video):
    setup_media(client, project_dir, synthetic_video)
    manager = proxy_manager(store.current())
    assert client.post("/api/project/open", json={"path": str(project_dir)}).status_code == 200
    assert proxy_manager(store.current()) is manager


def test_group_patch_returns_actual_counts(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    group = make_group(client, "A")
    condition = make_condition(client, group)
    client.patch(f"/api/media/{media['id']}", json={"group_id": group, "condition_id": condition})
    response = client.patch(f"/api/groups/{group}", json={"name": "renamed"})
    assert response.status_code == 200
    assert response.json()["media_count"] == 1
    assert response.json()["conditions"][0]["id"] == condition


@pytest.mark.parametrize("endpoint,payload", [("/api/groups", {"name": "   "})])
def test_blank_library_name_is_rejected(client, project_dir, endpoint, payload):
    client.post("/api/project/create", json={"name": "names", "path": str(project_dir)})
    assert client.post(endpoint, json=payload).status_code == 400


def test_delete_cancels_proxy_before_process_creation(client, project_dir, synthetic_video, monkeypatch):
    import app.proxy as proxy_module

    media = setup_media(client, project_dir, synthetic_video)
    manager = proxy_manager(store.current())
    manager.ffmpeg = synthetic_video  # Process creation is prohibited by the assertion below.
    entered, release = threading.Event(), threading.Event()
    original_run = manager._run

    def delayed_run(*args):
        entered.set()
        assert release.wait(5)
        original_run(*args)

    def forbidden_process(*args, **kwargs):
        pytest.fail("a cancelled job must not create a process")

    monkeypatch.setattr(manager, "_run", delayed_run)
    monkeypatch.setattr(proxy_module.subprocess, "Popen", forbidden_process)
    manager.start(media["id"], media)
    assert entered.wait(5)
    job = manager.jobs[media["id"]]
    errors = []

    def remove():
        try:
            manager.delete(media["id"])
        except Exception as exc:
            errors.append(exc)

    deleting = threading.Thread(target=remove)
    deleting.start()
    try:
        assert job.cancelled.wait(5)
    finally:
        release.set()
        deleting.join(10)
    assert not deleting.is_alive() and not errors
    assert manager.status(media["id"])["status"] == "idle"
    assert not list((project_dir / "cache" / "proxy").iterdir())


def test_media_delete_stops_proxy_writer(client, project_dir, synthetic_video, monkeypatch):
    import app.proxy as proxy_module

    media = setup_media(client, project_dir, synthetic_video)
    manager = proxy_manager(store.current())
    manager.ffmpeg = synthetic_video
    started = threading.Event()

    class Process:
        returncode = None

        def __init__(self, command, **kwargs):
            Path(command[-1]).write_bytes(b"partial")
            started.set()

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def wait(self, timeout=None):
            assert self.returncode is not None
            return self.returncode

    monkeypatch.setattr(proxy_module.subprocess, "Popen", Process)
    manager.start(media["id"], media)
    assert started.wait(5)
    response = client.delete(f"/api/media/{media['id']}")
    assert response.status_code == 200
    assert client.get("/api/media").json() == []
    assert not list((project_dir / "cache" / "proxy").iterdir())
    assert synthetic_video.is_file()


def test_relink_broken_video_returns_readable_error(client, project_dir, synthetic_video, tmp_path):
    media = setup_media(client, project_dir, synthetic_video)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"broken")
    response = client.post(f"/api/media/{media['id']}/relink", json={"path": str(broken)})
    assert response.status_code == 400
    assert response.json()["code"] == "probe_failed"
    assert client.get(f"/api/media/{media['id']}").json()["file_path"] == str(synthetic_video)


def test_metadata_without_decodable_frame_is_rejected(tmp_path, monkeypatch):
    import cv2
    import app.media as media_module

    path = tmp_path / "metadata-only.mp4"
    path.write_bytes(b"metadata")

    class Capture:
        released = False

        def isOpened(self):
            return True

        def get(self, prop):
            return {cv2.CAP_PROP_FPS: 30, cv2.CAP_PROP_FRAME_COUNT: 90,
                    cv2.CAP_PROP_FRAME_WIDTH: 320, cv2.CAP_PROP_FRAME_HEIGHT: 240}.get(prop, 0)

        def set(self, prop, value):
            return True

        def read(self):
            return False, None

        def release(self):
            self.released = True

    capture = Capture()
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: capture)
    with pytest.raises(media_module.ProbeError):
        media_module.probe_video(path)
    assert capture.released


def test_dialog_error_is_not_reported_as_user_cancellation(client, tmp_path, monkeypatch):
    import app.api.system as system_module

    monkeypatch.delenv("FLAMESENSE_DISABLE_DIALOGS")
    monkeypatch.setattr(system_module, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(system_module, "_powershell_path", lambda: Path("powershell.exe"))

    def dialog_failure(args, **kwargs):
        Path(args[args.index("-OutFile") + 1]).write_text(
            '{"paths": [], "cancelled": true, "error": "dialog failure"}', encoding="utf-8")

    monkeypatch.setattr(system_module.subprocess, "run", dialog_failure)
    response = client.post("/api/system/pick-files", json={})
    assert response.status_code == 500
    assert response.json()["code"] == "dialog_failed"
    assert not list(tmp_path.glob("dialog-*.json"))


def test_unicode_case_duplicate_is_detected(client, project_dir, synthetic_video, tmp_path):
    folder = tmp_path / "Ä-Footage"
    folder.mkdir()
    source = folder / "CLIP.mp4"
    shutil.copy2(synthetic_video, source)
    setup_media(client, project_dir, source)
    response = client.post("/api/media/import", json={"paths": [str(source).lower()]})
    assert response.status_code == 200
    assert response.json()["duplicates"] == 1
    assert len(client.get("/api/media").json()) == 1


def test_restored_file_status_is_persisted(client, project_dir, synthetic_video, tmp_path):
    media = setup_media(client, project_dir, synthetic_video)
    moved = tmp_path / "moved.mp4"
    synthetic_video.replace(moved)
    try:
        assert client.get("/api/media").json()[0]["status"] == "missing"
    finally:
        moved.replace(synthetic_video)
    assert client.get("/api/media").json()[0]["status"] == "online"
    assert store.current().db.query_one("SELECT status FROM media_assets WHERE id = ?", (media["id"],))["status"] == "online"


def test_cache_cleanup_cannot_escape_cache_root(client, project_dir, synthetic_video):
    from app.errors import AppError
    from app.media import MediaService

    setup_media(client, project_dir, synthetic_video)
    outside = project_dir / "cache" / "keep.mp4"
    outside.write_bytes(b"keep")
    manager = proxy_manager(store.current())
    with pytest.raises(AppError):
        manager.delete("..\\keep")
    with pytest.raises(AppError):
        MediaService(store.current())._invalidate_cache("..\\keep")
    assert outside.read_bytes() == b"keep"
