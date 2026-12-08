# 文件职责：通过浏览器调试协议驱动测试页面，并提供截图和异常信息。
"""Interactive UI probe driven through the Chrome DevTools Protocol.

Used during development to verify the real rendered workspace (not just the
bundle) in headless Edge: it clicks a media row, checks the <video> element,
moves the playhead and captures screenshots.

Usage:
    python tools/ui_probe.py --cdp http://127.0.0.1:9222 --out .runtime
"""

from __future__ import annotations

import argparse
import base64
import json
import time
import urllib.request
from pathlib import Path

from websockets.sync.client import connect


class Session:
    def __init__(self, ws_url: str):
        self.ws = connect(ws_url, max_size=80_000_000)
        self.next_id = 0
        self.events: list[dict] = []

    # 按调试消息 ID 匹配响应，等待上限单位为秒。等待期间的浏览器事件单独记录。
    def call(self, method: str, params: dict | None = None, timeout: float = 20.0):
        self.next_id += 1
        call_id = self.next_id
        self.ws.send(json.dumps({"id": call_id, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            message = json.loads(self.ws.recv(timeout=max(.1, deadline-time.time())))
            if message.get("id") == call_id:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message.get("result", {})
            self.events.append(message)
        raise TimeoutError(method)

    # 把 JavaScript 异常转成测试错误，避免空结果被误判为通过。
    def evaluate(self, expression: str):
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if result.get("exceptionDetails"):
            detail=result["exceptionDetails"]
            raise RuntimeError(detail.get("exception",{}).get("description",detail.get("text","JavaScript evaluation failed")))
        return result.get("result", {}).get("value")

    def screenshot(self, path: Path):
        data = self.call("Page.captureScreenshot", {"format": "png"})["data"]
        path.write_bytes(base64.b64decode(data))
        return path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp", default="http://127.0.0.1:9222")
    parser.add_argument("--out", default=".runtime")
    parser.add_argument("--proxy", action="store_true", help="generate an H.264 proxy if the codec is unsupported")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    targets = json.load(urllib.request.urlopen(f"{args.cdp}/json"))
    page = next(t for t in targets if t.get("type") == "page" and "127.0.0.1" in t.get("url", ""))
    session = Session(page["webSocketDebuggerUrl"])
    session.call("Runtime.enable")
    session.call("Page.enable")

    for _ in range(60):
        if session.evaluate("document.querySelectorAll('.media-row').length"):
            break
        time.sleep(0.25)

    print("media rows:", session.evaluate("document.querySelectorAll('.media-row').length"))
    print("clicking first media row")
    session.evaluate("document.querySelector('.media-row').click()")
    time.sleep(3.0)

    state = session.evaluate(
        """(() => {
        const v = document.querySelector('video');
        return {
          hasVideo: !!v,
          duration: v ? v.duration : null,
          videoWidth: v ? v.videoWidth : null,
          videoHeight: v ? v.videoHeight : null,
          readyState: v ? v.readyState : null,
          error: v && v.error ? v.error.code : null,
          tabs: [...document.querySelectorAll('.tab')].map(t => t.textContent.trim()),
          playerVisible: !!document.querySelector('.player'),
          dockText: (document.querySelector('.dock-time') || {}).textContent || '',
          bodyOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth
        };
      })()"""
    )
    print("player state:", json.dumps(state, ensure_ascii=False))
    session.screenshot(out / "shot-player.png")

    if args.proxy and session.evaluate("!!document.querySelector('.stage-error.proxy')"):
        print("codec unsupported -> generating H.264 proxy")
        session.evaluate("document.querySelector('.stage-error.proxy .btn.primary')?.click()")
        deadline = time.time() + 240
        decoded = False
        while time.time() < deadline:
            time.sleep(2)
            probe = session.evaluate(
                "(() => { const v=document.querySelector('video'); return {w: v?v.videoWidth:0, t: (document.querySelector('.dock-time')||{}).textContent, overlay: !!document.querySelector('.stage-error.proxy')}; })()"
            )
            if probe and probe.get("w"):
                decoded = True
                print("proxy decoded:", json.dumps(probe, ensure_ascii=False))
                break
        print("proxy decode success:", decoded)
        session.screenshot(out / "shot-proxy.png")

    session.evaluate(
        """(() => {
          const track = document.querySelector('.timeline-track');
          if (!track) return 'no track';
          const r = track.getBoundingClientRect();
          const x = r.left + r.width * 0.62;
          const y = r.top + r.height * 0.5;
          track.dispatchEvent(new MouseEvent('mousedown', {clientX: x, clientY: y, bubbles: true}));
          window.dispatchEvent(new MouseEvent('mouseup', {clientX: x, clientY: y, bubbles: true}));
          return 'seeked';
        })()"""
    )
    time.sleep(1.2)
    seek = session.evaluate(
        """(() => {
          const v = document.querySelector('video');
          return {time: v ? v.currentTime : null, dock: (document.querySelector('.dock-time') || {}).textContent};
        })()"""
    )
    print("after timeline click:", json.dumps(seek, ensure_ascii=False))
    session.screenshot(out / "shot-player-seek.png")

    session.evaluate("document.querySelector('.rail-item:nth-child(3)').click()")
    time.sleep(0.6)
    print("roadmap modal:", session.evaluate("!!document.querySelector('.modal')"))
    session.screenshot(out / "shot-roadmap.png")
    session.evaluate("document.querySelector('.modal-foot .btn')?.click()")

    issues = []
    for event in session.events:
        if event.get("method") == "Runtime.exceptionThrown":
            issues.append(str(event["params"]["exceptionDetails"].get("text")))
    print("runtime exceptions:", issues or "none")

    session.ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
