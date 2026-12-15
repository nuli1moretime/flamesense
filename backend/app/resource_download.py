"""有界内存的可恢复下载。临时文件跨重试保留，完整校验后才发布。

来源和 SHA256 由随程序发布的清单固定，下载服务器返回的内容不能
自行更改模型版本。HTTP Range 不被支持时从头下载，避免错误拼接。
"""
# 下载器只负责可恢复传输和 SHA256 校验；校验通过后才将临时文件发布为目标文件。
import hashlib
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, target, checksum, *, size=None, progress=lambda done, total: None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and digest(target) == checksum:
        progress(target.stat().st_size, size)
        return
    part = target.with_name(target.name + ".part")
    for attempt in range(3):
        offset = part.stat().st_size if part.exists() else 0
        if offset and ((size is not None and offset >= size)):
            if offset == size and digest(part) == checksum:
                part.replace(target)
                progress(size, size)
                return
            part.unlink()
            offset = 0
        try:
            headers = {"User-Agent": "FlameSense-model-installer/1", "Accept-Encoding": "identity"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            with urlopen(Request(url, headers=headers), timeout=45) as response:
                resumed = response.status == 206
                if resumed:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match or int(match[1]) != offset or (size is not None and int(match[3]) != size):
                        raise ValueError("服务器返回了不匹配的下载区间")
                else:
                    offset = 0
                with part.open("ab" if resumed else "wb") as output:
                    done = offset
                    for chunk in iter(lambda: response.read(1024 * 1024), b""):
                        output.write(chunk)
                        done += len(chunk)
                        progress(done, size)
            if size is not None and part.stat().st_size != size:
                raise OSError("下载长度不完整，将在重试时续传")
            if digest(part) != checksum:
                part.unlink()
                raise ValueError("下载文件校验失败")
            part.replace(target)
            return
        except HTTPError as exc:
            if exc.code == 416:
                part.unlink(missing_ok=True)
            if attempt == 2:
                raise
        except (OSError, URLError, ValueError, HTTPException):
            if attempt == 2:
                raise
        time.sleep(attempt + 1)
