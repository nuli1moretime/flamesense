# 文件职责：用独立项目验收 Windows 桌面包的运行环境、核心流程和退出清理。
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.request
import zipfile

import cv2
import httpx
import numpy as np

from phase2_ui_check import free_port, wait_for
from ui_probe import Session


def window_for(pid: int, title: str) -> int:
    """按进程 ID 和标题查找本次测试的窗口，避免操作用户的其他窗口。"""
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    matches = []

    @callback_type
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            caption = ctypes.create_unicode_buffer(1024)
            user32.GetWindowTextW(hwnd, caption, len(caption))
            if title in caption.value:
                matches.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return matches[0] if matches else 0


def make_clip(path: Path) -> None:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 15, (320, 240))
    assert writer.isOpened()
    try:
        for i in range(60):
            frame = np.zeros((240, 320, 3), np.uint8)
            cv2.rectangle(frame, (145, 190 - i), (175, 215), (0, 150, 255), -1)
            writer.write(frame)
    finally:
        writer.release()


def main() -> None:
    parser = argparse.ArgumentParser(description="FlameSense 桌面包验收")
    parser.add_argument("exe", type=Path)
    parser.add_argument("--dev-root", type=Path)
    parser.add_argument("--diagnostic-no-sandbox", action="store_true", help="仅隔离测试 Chromium 启动问题")
    args = parser.parse_args()
    exe = args.exe.resolve(strict=True)
    scratch_root = Path(".runtime/desktop-check").resolve()
    scratch_root.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="smoke-", dir=scratch_root))
    desktop_data = scratch / "desktop"
    port, cdp = free_port(), free_port()
    # 清除开发依赖变量，仅开发版可显式使用本机解释器。
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTHON", "FLAMESENSE_", "ELECTRON_"))}
    windows = Path(env.get("SYSTEMROOT", r"C:\Windows"))
    # 桌面包验收不依赖本机安装的模型；真实深度学习模型另有独立验收脚本。
    env.update(PATH=os.pathsep.join(map(str, [windows / "System32", windows])),
               FLAMESENSE_DESKTOP_DATA=str(desktop_data), FLAMESENSE_PORT=str(port),
               FLAMESENSE_SEGMENTER="opencv")
    command = [str(exe), f"--remote-debugging-port={cdp}"]
    if args.diagnostic_no_sandbox:
        command.append("--no-sandbox")
    if args.dev_root:
        command.append(str(args.dev_root.resolve(strict=True)))
        env["FLAMESENSE_PYTHON"] = os.environ.get("FLAMESENSE_PYTHON", r"D:\python\python.exe")

    with (scratch / "electron.log").open("wb") as log:
        process = subprocess.Popen(command, cwd=scratch, env=env, stdout=log, stderr=log,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            backend = desktop_data / "runtime" / "backend.json"
            def runtime_ready():
                code = process.poll()
                if code is not None:
                    raise RuntimeError(f"Electron 启动退出：{code:#x}，日志：{scratch}")
                return backend.is_file()

            wait_for(runtime_ready, timeout=40)
            info = json.loads(backend.read_text(encoding="utf-8"))
            base = info["url"]
            with httpx.Client(base_url=base, headers={"X-Flame-Token": info["token"]}, trust_env=False, timeout=10) as api:
                health = wait_for(lambda: api.get("/api/health").raise_for_status().json())
                system = api.get("/api/system/info").raise_for_status().json()
                assert system["electron_available"] and system["frontend_built"]
                if not args.dev_root:
                    assert health["python"].startswith("3.13.") and health["opencv"] and system["ffmpeg_available"]

                def page_target():
                    with urllib.request.urlopen(f"http://127.0.0.1:{cdp}/json", timeout=2) as response:
                        return next(item for item in json.load(response) if item.get("url", "").startswith(base))

                page = Session(wait_for(page_target)["webSocketDebuggerUrl"])
                wait_for(lambda: page.evaluate("!!document.querySelector('.welcome') && window.flameShell?.isElectron"))
                assert page.evaluate("window.__FLAME_BOOT__.mode === 'electron' && typeof window.require === 'undefined'")
                caption = "FlameSense 测试文件选择"
                page.evaluate(f"void window.flameShell.pickFiles({{title:{json.dumps(caption)},multiple:false}}).then(value=>window.__pickResult=value)")
                dialog = wait_for(lambda: window_for(process.pid, caption))
                ctypes.windll.user32.PostMessageW(dialog, 0x0010, 0, 0)
                assert wait_for(lambda: page.evaluate("window.__pickResult?.cancelled"))

                if not args.dev_root:
                    project = scratch / "燃烧实验 测试项目"
                    api.post("/api/project/create", json={"path": str(project), "name": "桌面包验收"}).raise_for_status()
                    video = scratch / "test clip.mp4"
                    make_clip(video)
                    imported = api.post("/api/media/import", json={"paths": [str(video)]}).raise_for_status().json()
                    media = imported["items"][0]["media"]["id"]
                    root = f"/api/media/{media}"
                    api.post(root + "/proxy").raise_for_status()
                    proxy = wait_for(lambda: (p if (p := api.get(root + "/proxy").json())["status"] in {"ready", "failed"} else None), timeout=35)
                    assert proxy["status"] == "ready", proxy
                    page.call("Page.reload")
                    wait_for(lambda: page.evaluate("!!document.querySelector('.media-row')"))
                    page.evaluate("document.querySelector('.media-row').click()")
                    wait_for(lambda: page.evaluate("document.querySelector('video')?.readyState >= 2"))
                    assert "/proxy/stream" in page.evaluate("document.querySelector('video').src")
                    analysis = root + "/analysis"
                    cfg = api.get(analysis + "/config").raise_for_status().json()["config"]
                    run_id = api.post(analysis + "/runs", json=cfg).raise_for_status().json()["id"]
                    wait_for(lambda: any(row["id"] == run_id and row["status"] == "completed" for row in api.get(analysis + "/runs").json()))
                    assert api.get(f"{analysis}/runs/{run_id}/frames").raise_for_status().json()
                    passes = f"{analysis}/runs/{run_id}/event-passes"
                    pass_id = api.post(passes, json={}).raise_for_status().json()["id"]
                    wait_for(lambda: any(row["id"] == pass_id and row["status"] == "completed" for row in api.get(passes).json()))
                    for kind in ("xlsx", "csv"):
                        result = api.post("/api/exports", json={"media_ids": [media], "format": kind}).raise_for_status()
                        with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
                            assert archive.testzip() is None
                            assert any(name.endswith(".xml" if kind == "xlsx" else ".csv") for name in archive.namelist())
                    page.screenshot(scratch / "workspace.png")

                window = wait_for(lambda: window_for(process.pid, "FlameSense"))
                ctypes.windll.user32.PostMessageW(window, 0x0010, 0, 0)
                assert process.wait(timeout=20) == 0
                assert "backend stopped" in (desktop_data / "runtime" / "backend.log").read_text(encoding="utf-8")
                print(f"桌面验收通过：{scratch}")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


if __name__ == "__main__":
    main()
