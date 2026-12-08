# 文件职责：通过 Windows 凭据接口保存和读取 API 密钥，将密钥与项目配置分开管理。
"""Windows Credential Manager storage. Secrets never enter project/config JSON."""
import ctypes
from ctypes import wintypes
import os
from .errors import bad_request


class Credential(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


def _api():
    if os.name != "nt":
        raise bad_request("当前系统不支持 Windows 安全凭据存储，云端服务保持停用")
    api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    api.CredWriteW.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(Credential))]
    api.CredReadW.restype = wintypes.BOOL
    api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    api.CredDeleteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    return api


# 用项目、服务地址和模式生成凭据标识，避免项目或服务切换时错误复用密钥。
def target(ctx, endpoint, mode):
    import hashlib
    digest = hashlib.sha256(f"{ctx.id}|{endpoint}|{mode}".encode()).hexdigest()
    return f"FlameSense/cloud/{digest}"


def save_key(name, secret):
    api = _api()
    if not secret:
        if not api.CredDeleteW(name, 1, 0) and ctypes.get_last_error() != 1168:
            raise bad_request("无法移除安全凭据")
        return
    data = secret.encode("utf-16-le")
    blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    record = Credential(Type=1, TargetName=name, CredentialBlobSize=len(data), CredentialBlob=blob, Persist=2, UserName="FlameSense")
    if not api.CredWriteW(ctypes.byref(record), 0):
        raise bad_request("无法保存安全凭据，未写入明文备用文件")


def read_key(name):
    api = _api()
    record = ctypes.POINTER(Credential)()
    if not api.CredReadW(name, 1, 0, ctypes.byref(record)):
        if ctypes.get_last_error() == 1168:
            return None
        raise bad_request("无法读取安全凭据")
    try:
        return ctypes.string_at(record.contents.CredentialBlob, record.contents.CredentialBlobSize).decode("utf-16-le")
    finally:
        api.CredFree(record)
