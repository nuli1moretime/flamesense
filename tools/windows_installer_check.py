# 文件职责：通过临时安装目录验收 NSIS 安装、覆盖、卸载和项目保留。
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import winreg

PRODUCT = r"Software\FlameSense"
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\FlameSense"
REG_ACCESS = winreg.KEY_READ | winreg.KEY_WOW64_64KEY


def registered(key: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, REG_ACCESS):
            return True
    except FileNotFoundError:
        return False


def value(key: str, name: str) -> str:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, REG_ACCESS) as handle:
        return winreg.QueryValueEx(handle, name)[0]


def run_setup(exe: Path, destination: Path, expected: int = 0) -> None:
    # NSIS 的 /D 必须是最后一项，路径包含空格时也不能加引号。
    command = f'"{exe}" /S /D={destination}'
    result = subprocess.run(command, executable=str(exe), timeout=120, check=False,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == expected, f"安装退出码 {result.returncode}，期望 {expected}"


def run_uninstall(uninstaller: Path) -> None:
    subprocess.run([str(uninstaller), "/S"], timeout=60, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    # NSIS 先把卸载器复制到临时目录再启动子进程，等待实际清理完成。
    deadline = time.monotonic() + 60
    while registered(UNINSTALL) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not registered(UNINSTALL), "卸载注册项未清理"


def check_locked(exe: Path, installer: Path, target: Path) -> None:
    # 模拟正在使用的程序入口，确认更新在改动旧版本前返回错误。
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(exe), 0x80000000, 0, None, 3, 0, None)
    assert handle not in (None, ctypes.c_void_p(-1).value)
    try:
        run_setup(installer, target, expected=3)
    finally:
        kernel.CloseHandle(handle)


def main() -> None:
    parser = argparse.ArgumentParser(description="FlameSense 安装包生命周期验收")
    parser.add_argument("setup", type=Path)
    args = parser.parse_args()
    shortcut = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/FlameSense.lnk"
    if registered(PRODUCT) or registered(UNINSTALL) or shortcut.exists():
        raise SystemExit("检测到现有安装或快捷方式，跳过临时安装，以免覆盖用户设置。")

    scratch = Path(tempfile.mkdtemp(prefix="FlameSense 安装验收 "))
    installer = scratch / "FlameSense-Setup.exe"
    shutil.copyfile(args.setup.resolve(strict=True), installer)
    target = scratch / "程序 测试目录"
    project = scratch / "独立项目"
    project.mkdir()
    sample = project / "项目保留检查.txt"
    sample.write_text("项目数据应保持原样", encoding="utf-8")
    installed_exe = target / "app/FlameSense.exe"
    uninstaller = target / "app/Uninstall.exe"
    try:
        run_setup(installer, target)
        assert installed_exe.is_file() and uninstaller.is_file() and shortcut.is_file()
        assert Path(value(PRODUCT, "InstallLocation")) == target
        assert Path(value(UNINSTALL, "DisplayIcon")) == installed_exe
        print("首次安装、开始菜单快捷方式和卸载注册项通过", flush=True)
        subprocess.run([sys.executable, "tools/desktop_package_check.py", str(installed_exe)], check=True, timeout=100)

        check_locked(installed_exe, installer, target)
        assert not (target / ".incoming").exists()
        print("入口文件占用时正确阻止覆盖", flush=True)

        build_info = target / "app/BUILD-INFO.json"
        original = build_info.read_bytes()
        build_info.write_text('{"test":"old copy"}', encoding="utf-8")
        user_file = target / "用户文件.txt"
        user_file.write_text("保留", encoding="utf-8")
        run_setup(installer, target)
        assert build_info.read_bytes() == original and not (target / ".previous").exists()
        assert sample.read_text(encoding="utf-8") == "项目数据应保持原样"
        assert user_file.read_text(encoding="utf-8") == "保留"
        print("同版本覆盖安装还原程序文件并保留独立项目", flush=True)

        inside = target / "app/非安装文件.txt"
        inside.write_text("保留", encoding="utf-8")
        run_uninstall(uninstaller)
        assert not registered(PRODUCT) and not shortcut.exists() and not installed_exe.exists()
        assert inside.is_file() and user_file.is_file() and sample.is_file()
        print(json.dumps({"result": "通过", "test_directory": str(scratch)}, ensure_ascii=False), flush=True)
    finally:
        if registered(PRODUCT) and Path(value(PRODUCT, "InstallLocation")) == target and uninstaller.is_file():
            run_uninstall(uninstaller)


if __name__ == "__main__":
    main()
