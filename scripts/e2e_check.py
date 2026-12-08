# 文件职责：通过真实本地 HTTP 接口验收静态页面、项目创建、视频导入和流式播放。
"""End-to-end acceptance check against a running FlameSense backend.

Usage:
    python scripts/e2e_check.py --base http://127.0.0.1:8731 --token <token> \
        --project "C:\\path\\new-project" --video "C:\\path\\clip.mp4"

It exercises the real HTTP surface the renderer uses: static bundle, project
creation, real video import, byte-range streaming, thumbnails and validation.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

OK = "\u2713"
BAD = "\u2717"
results: list[tuple[bool, str]] = []


def check(condition: bool, label: str, detail: str = "") -> bool:
    results.append((bool(condition), label))
    mark = OK if condition else BAD
    print(f"  {mark} {label}" + (f"  [{detail}]" if detail else ""))
    return bool(condition)


# 调用者传入用于验收的新项目目录和测试素材。令牌仅用于本地接口认证。
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8731")
    parser.add_argument("--token", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--video", required=True)
    args = parser.parse_args()

    base = args.base.rstrip("/")
    headers = {"X-Flame-Token": args.token}
    video = Path(args.video)
    project_dir = Path(args.project)

    with httpx.Client(base_url=base, headers=headers, timeout=60.0, trust_env=False) as client:
        print("1. Backend and static bundle")
        health = client.get("/api/health")
        check(health.status_code == 200, "health endpoint", str(health.status_code))
        info = client.get("/api/system/info").json()
        check(info["opencv_version"] is not None, "OpenCV available", str(info["opencv_version"]))
        page = client.get("/")
        check(page.status_code == 200, "index served", str(page.status_code))
        check("__FLAME_BOOT__" in page.text, "boot token injected into index")
        check("/static/app.js" in page.text, "bundle referenced")
        app_js = client.get("/static/app.js")
        check(app_js.status_code == 200 and len(app_js.content) > 50_000, "bundle served", f"{len(app_js.content)} bytes")
        css = client.get("/static/app.css")
        check(css.status_code == 200 and len(css.content) > 5_000, "stylesheet served", f"{len(css.content)} bytes")

        print("2. Auth")
        with httpx.Client(base_url=base, timeout=10.0, trust_env=False) as anon:
            check(anon.get("/api/project").status_code == 401, "API rejects missing token")

        print("3. Project lifecycle")
        existing = client.get("/api/project").json()
        if existing:
            client.post("/api/project/close")
        if project_dir.exists() and any(project_dir.iterdir()):
            print(f"  ! reusing non-empty project folder {project_dir}")
            opened = client.post("/api/project/open", json={"path": str(project_dir)})
            check(opened.status_code == 200, "reopen existing project", str(opened.status_code))
            created = opened.json()
        else:
            project_dir.mkdir(parents=True, exist_ok=True)
            created = client.post(
                "/api/project/create",
                json={"name": "验收项目", "path": str(project_dir), "description": "e2e"},
            ).json()
            check(bool(created.get("id")), "project created", created.get("id", "")[:8])
        check((project_dir / "project.fireproj").is_file(), "manifest written")
        check((project_dir / "project.db").is_file(), "sqlite database written")

        print("4. Video import")
        before = {m["id"] for m in client.get("/api/media").json()}
        imported = client.post("/api/media/import", json={"paths": [str(video)]}).json()
        check(imported["imported"] == 1 or imported["duplicates"] == 1, "video imported", json.dumps(imported["items"][0].get("error") or ""))
        media_list = client.get("/api/media").json()
        media = next(m for m in media_list if m["file_path"].lower() == str(video.resolve()).lower())
        check(media["width"] > 0 and media["height"] > 0, "resolution probed", f'{media["width"]}x{media["height"]}')
        check(bool(media["duration_s"]) and media["duration_s"] > 1, "duration probed", f'{media["duration_s"]} s')
        check(bool(media["fps"]), "fps probed", str(media["fps"]))
        check(media["status"] == "online", "status online")

        print("5. Playback transport")
        stream = client.get(f"/api/media/{media['id']}/stream", headers={"Range": "bytes=0-1023"})
        check(stream.status_code == 206, "range request returns 206", str(stream.status_code))
        check(len(stream.content) == 1024, "range length honoured", str(len(stream.content)))
        check(stream.headers.get("accept-ranges") == "bytes", "accept-ranges header")
        thumb = client.get(f"/api/media/{media['id']}/thumbnail", params={"time": 1.0, "width": 320})
        check(thumb.status_code == 200 and thumb.content[:2] == b"\xff\xd8", "jpeg thumbnail generated", f"{len(thumb.content)} bytes")

        print("6. Validation")
        report = client.get("/api/project/validate").json()
        check(report["media_total"] >= 1, "validation sees media", str(report["media_total"]))
        check(not any(i["level"] == "error" for i in report["issues"]), "no blocking issues")

        print("7. Persistence (SQLite + manifest reread)")
        reopened = client.post("/api/project/open", json={"path": str(project_dir)}).json()
        check(reopened["id"] == created["id"], "same project id after reopen")
        check(reopened["media_count"] == len(media_list), "media count persisted", str(reopened["media_count"]))
        tree = client.get("/api/project/tree").json()
        check(tree["media_total"] == len(media_list), "tree reflects media")

    failed = [label for ok, label in results if not ok]
    print()
    if failed:
        print(f"FAILED {len(failed)} / {len(results)} checks")
        for label in failed:
            print(f"  - {label}")
        return 1
    print(f"PASSED {len(results)} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
