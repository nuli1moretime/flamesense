# 文件职责：提供隔离后端及无头 Edge 的通用回归环境和清理流程。
"""Isolated stage-two UI regression against headless Edge and a private backend.

Creates only disposable files under .runtime/phase2-ui. Does not open or alter
the user's sample project, running backend, or regular browser profile.
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid

import cv2
import httpx
import numpy as np

from ui_probe import Session

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    # Avoid Windows ephemeral client ports racing the backend's startup probe.
    for _ in range(100):
        candidate = random.randint(18000, 24000)
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
    raise RuntimeError("no free test port")


# 等待可观察状态。网络和解码耗时不固定，固定睡眠会掩盖竞态或让测试偶发失败。
def wait_for(action, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = action()
            if value:
                return value
        except (OSError, httpx.HTTPError, StopIteration):
            pass
        time.sleep(0.1)
    raise AssertionError("timed out waiting for test state")


# 每次使用独立项目目录、端口和浏览器配置。额外检查复用该环境，退出时清理本次进程。
def main(extra_check=None):
    output = ROOT / ".runtime" / ("phase3-ui" if extra_check else "phase2-ui") / uuid.uuid4().hex[:8]
    output.mkdir(parents=True)
    port, cdp_port = free_port(), free_port()
    token = uuid.uuid4().hex
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ, "FLAMESENSE_TOKEN": token,
           "FLAMESENSE_HOME": str(output / "home"),
           "FLAMESENSE_RUNTIME_DIR": str(output),
           "FLAMESENSE_DISABLE_DIALOGS": "1",
           "PYTHONPATH": os.pathsep.join([str(ROOT / "vendor/python"), str(ROOT / "backend")]),
           "PYTHONIOENCODING": "utf-8"}
    processes, checks = [], []
    session = None
    with (output / "backend.log").open("w", encoding="utf-8") as log, (output / "edge.log").open("w", encoding="utf-8") as edge_log:
        try:
            backend = subprocess.Popen([sys.executable, "-m", "app.main", "--port", str(port), "--no-write-runtime"],
                cwd=ROOT / "backend", env=env, stdout=log, stderr=log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            processes.append(backend)
            with httpx.Client(base_url=base, headers={"X-Flame-Token": token}, trust_env=False, timeout=15) as api:
                wait_for(lambda: api.get("/api/health").status_code == 200)
                project = output / "project"
                assert api.post("/api/project/create", json={"name": "Stage two UI regression", "path": str(project)}).status_code == 201
                media_items = []
                for seconds in (3, 6):
                    video = output / f"clip-{seconds}.mp4"
                    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 15, (320, 240))
                    assert writer.isOpened()
                    try:
                        for index in range(seconds * 15):
                            frame = np.zeros((240, 320, 3), dtype=np.uint8)
                            frame[:] = (30, 28, 26)
                            cv2.rectangle(frame, (140, 180 - index % 80), (180, 200), (30, 120, 230), -1)
                            writer.write(frame)
                    finally:
                        writer.release()
                    media = api.post("/api/media/import", json={"paths": [str(video)]}).json()["items"][0]["media"]
                    response = api.post(f"/api/media/{media['id']}/proxy")
                    assert response.status_code == 200, response.text
                    status = wait_for(lambda: (state if (state := api.get(f"/api/media/{media['id']}/proxy").json())["status"] in ("ready", "failed") else None), timeout=40)
                    assert status["status"] == "ready", status
                    media_items.append((media, status))
                checks.append("two real video imports and H.264 proxies")

                edge = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe"
                browser = subprocess.Popen([str(edge), "--headless=new", "--disable-gpu", "--no-first-run",
                    "--no-default-browser-check", f"--remote-debugging-port={cdp_port}",
                    f"--user-data-dir={output / 'edge-profile'}", "--window-size=1680,1000", base],
                    stdout=edge_log, stderr=edge_log,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                processes.append(browser)

                def page_target():
                    with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=2) as response:
                        return next(item for item in json.load(response) if item.get("type") == "page" and base in item.get("url", ""))

                page = wait_for(page_target)
                session = Session(page["webSocketDebuggerUrl"])
                session.call("Runtime.enable")
                session.call("Page.enable")
                session.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.__uiErrors=[];addEventListener('error',e=>__uiErrors.push(e.message));addEventListener('unhandledrejection',e=>__uiErrors.push(String(e.reason)));"})
                session.call("Page.reload")
                evaluate = session.evaluate
                wait_for(lambda: evaluate("document.querySelectorAll('.media-row').length===2"))
                evaluate("document.querySelectorAll('.media-row')[0].click()")
                wait_for(lambda: evaluate("document.querySelector('video')?.readyState>=2"))
                assert evaluate("document.querySelector('video').videoWidth") == 320
                checks.append("real decoded player frame")
                evaluate("document.querySelector('.transport-button.primary').click()")
                wait_for(lambda: evaluate("document.querySelector('video').currentTime>0.25"))
                evaluate("document.querySelector('.transport-button.primary').click()")
                before = evaluate("document.querySelector('video').currentTime")
                evaluate("document.querySelector('[title=\"下一帧 (→)\"]').click()")
                after = evaluate("document.querySelector('video').currentTime")
                assert abs(after - (round(before * 15) + 1) / 15) < 0.003
                checks.append("play, pause and one-frame step")
                evaluate("document.querySelector('.speed select').value='2';document.querySelector('.speed select').dispatchEvent(new Event('change',{bubbles:true}))")
                assert evaluate("document.querySelector('video').playbackRate") == 2
                checks.append("playback speed")
                evaluate("(() => {const n=document.querySelector('.timeline-track'),r=n.getBoundingClientRect();n.dispatchEvent(new MouseEvent('mousedown',{button:0,clientX:r.left+r.width*.62,bubbles:true}));window.dispatchEvent(new MouseEvent('mouseup'));})()")
                wait_for(lambda: evaluate("Math.abs(document.querySelector('video').currentTime/document.querySelector('video').duration-.62)<.01"))
                checks.append("timeline ruler seeks player")
                evaluate("document.querySelector('.transport-button.primary').click();document.querySelectorAll('.media-row')[1].click()")
                wait_for(lambda: evaluate("document.querySelector('video')?.readyState>=2 && document.querySelector('video').duration>5"))
                assert evaluate("document.querySelector('video').paused && document.querySelector('video').currentTime<.2")
                assert evaluate("document.querySelector('video').playbackRate") == 2
                checks.append("transport preferences survive video switches")
                assert "00:00:06" in evaluate("document.querySelector('.dock-time').textContent")
                checks.append("switching clips resets time, duration and play state")
                evaluate("document.querySelector('.tab.active .tab-close').click()")
                wait_for(lambda: evaluate("document.querySelector('video')?.duration<4"))
                checks.append("closing active tab selects previous clip")
                # Remove a dragging timeline without sending mouseup; cleanup must still run.
                evaluate("(() => {const n=document.querySelector('.timeline-track'),r=n.getBoundingClientRect();n.dispatchEvent(new MouseEvent('mousedown',{button:0,clientX:r.left+r.width*.4,bubbles:true}));document.querySelector('.tab.active .tab-close').click();})()")
                evaluate("window.dispatchEvent(new MouseEvent('mousemove',{clientX:100}));window.dispatchEvent(new MouseEvent('mouseup'))")
                assert evaluate("!document.querySelector('video')")
                assert evaluate("document.querySelector('.rail-item.active')?.textContent.includes('概览')")
                checks.append("drag cleanup and overview fallback after closing last clip")
                assert evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth")
                assert evaluate("window.__uiErrors") == []
                checks.append("no horizontal overflow or unhandled browser exceptions")
                session.screenshot(output / "overview.png")
                evaluate("document.querySelectorAll('.media-row')[0].click()")
                wait_for(lambda: evaluate("document.querySelector('video')?.readyState>=2"))
                assert "0.0s" in evaluate("document.querySelector('.ruler').textContent")
                checks.append("zero and fractional timeline labels")
                session.screenshot(output / "player.png")

                # Force a rejected rename through the existing UI and check its error handling.
                evaluate("""window.__nativeFetch=window.fetch;window.fetch=(url,options)=>
                  options?.method==='PATCH' && String(url).includes('/api/media/')
                    ? Promise.resolve(new Response(JSON.stringify({detail:'test rejection',code:'test'}),{status:400,headers:{'Content-Type':'application/json'}}))
                    : window.__nativeFetch(url,options);""")
                session.call("Runtime.evaluate", {"expression": "document.querySelector('.name-field input').focus();document.querySelector('.name-field input').select()"})
                session.call("Input.insertText", {"text": "rejected rename"})
                evaluate("document.querySelector('.name-field input').blur()")
                wait_for(lambda: evaluate("document.querySelector('.name-field input').value==='clip-3'"))
                evaluate("window.fetch=window.__nativeFetch")
                assert evaluate("window.__uiErrors") == []
                checks.append("rejected rename restores persisted name without unhandled rejection")

                # Exercise failed and successful relinks on the disposable first source.
                old_path = Path(media_items[0][0]["file_path"])
                old_path.rename(old_path.with_suffix(".offline.mp4"))
                session.call("Page.reload")
                wait_for(lambda: evaluate("document.querySelectorAll('.media-row').length===2"))
                evaluate("document.querySelectorAll('.media-row')[0].click()")
                wait_for(lambda: evaluate("!!document.querySelector('.inspector .inline-alert .btn.primary')"))
                evaluate("document.querySelector('.inspector .inline-alert .btn.primary').click()")
                session.call("Runtime.evaluate", {"expression": "document.querySelector('.modal input').focus()"})
                session.call("Input.insertText", {"text": str(output / "missing.mp4")})
                evaluate("document.querySelector('.modal-foot .primary').click()")
                wait_for(lambda: evaluate("!!document.querySelector('.modal .form-error')"))
                assert evaluate("!!document.querySelector('.modal') && !document.querySelector('.modal-foot .primary').disabled")
                checks.append("failed relink retains modal, input and readable error")
                replacement = output / "replacement-h264.mp4"
                shutil.copy2(media_items[1][1]["output"], replacement)
                session.call("Runtime.evaluate", {"expression": "document.querySelector('.modal input').focus();document.querySelector('.modal input').select()"})
                session.call("Input.insertText", {"text": str(replacement)})
                evaluate("document.querySelector('.modal-foot .primary').click()")
                wait_for(lambda: evaluate("!document.querySelector('.modal') && document.querySelector('video')?.readyState>=2 && document.querySelector('video').duration>5"))
                assert "/proxy/stream" not in evaluate("document.querySelector('video').src")
                assert evaluate("window.__uiErrors") == []
                checks.append("successful relink reloads new source and duration without stale proxy")

                evaluate("window.__nativeFetch=window.fetch;window.fetch=(url,options)=>options?.method==='POST' && String(url)==='/api/groups' ? Promise.resolve(new Response(JSON.stringify({detail:'group rejected',code:'test'}),{status:400,headers:{'Content-Type':'application/json'}})) : window.__nativeFetch(url,options)")
                evaluate("document.querySelector('.sidebar-foot .btn').click()")
                session.call("Input.insertText", {"text": "Rejected group"})
                evaluate("document.querySelector('.modal-foot .primary').click()")
                wait_for(lambda: evaluate("!!document.querySelector('.modal .form-error')"))
                assert evaluate("!document.querySelector('.modal-foot .primary').disabled")
                assert evaluate("window.__uiErrors") == []
                evaluate("window.fetch=window.__nativeFetch;document.querySelector('.modal-head .icon-button').click()")
                checks.append("failed group creation stays editable without unhandled rejection")
                if extra_check:
                    extra_check(api, session, output, checks)
                result = {"passed": len(checks), "checks": checks, "output": str(output)}
                (output / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
                print(json.dumps(result, ensure_ascii=False))
        except Exception:
            if session:
                try:
                    session.screenshot(output / "failure.png")
                    (output / "ui-errors.json").write_text(json.dumps(session.evaluate("window.__uiErrors")), encoding="utf-8")
                except Exception:
                    pass
            raise
        finally:
            if session:
                session.ws.close()
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


if __name__ == "__main__":
    main()
