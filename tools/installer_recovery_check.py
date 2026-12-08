"""用独立产品名和临时目录验收 NSIS 恢复、覆盖、卸载；不接触正式安装。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid
import winreg
import zipfile


def main():
    app=Path(__file__).resolve().parents[1];token=uuid.uuid4().hex[:8]
    product='FlameSense-Recovery-Test-'+token
    root=Path(tempfile.mkdtemp(prefix=product+' ')).resolve();target=root/'安装目录'
    archive=app/'.runtime/desktop-package/downloads/nsis-3.12.zip'
    with zipfile.ZipFile(archive) as z:z.extractall(root/'compiler')
    compiler=next((root/'compiler').rglob('makensis.exe'))
    payload=root/'payload';payload.mkdir();(payload/'FlameSense.exe').write_bytes(b'installer-test-only')
    (payload/'.flamesense-package').write_text('0.5.0')
    manifest=root/'payload.nsh'
    manifest.write_text('!macro RemovePayload DEST\n  Delete "${DEST}\\FlameSense.exe"\n  Delete "${DEST}\\.flamesense-package"\n!macroend\n',encoding='utf-8-sig')
    setup=root/'Setup.exe'
    subprocess.run([compiler,'/V2','/INPUTCHARSET','UTF8','/DAPP_VERSION=0.5.0',f'/DPRODUCT_NAME={product}',f'/DPAYLOAD_DIR={payload}',f'/DPAYLOAD_MANIFEST={manifest}',f'/DOUTPUT_FILE={setup}',app/'scripts/windows-installer.nsi'],check=True,creationflags=subprocess.CREATE_NO_WINDOW)
    shortcut=Path(os.environ['APPDATA'])/f'Microsoft/Windows/Start Menu/Programs/{product}.lnk'
    key=f'Software\\{product}'
    def installed():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key,0,winreg.KEY_READ|winreg.KEY_WOW64_64KEY):return True
        except FileNotFoundError:return False
    assert not installed() and not shortcut.exists()
    def install():
        result=subprocess.run(f'"{setup}" /S /D={target}',executable=str(setup),timeout=120,creationflags=subprocess.CREATE_NO_WINDOW)
        assert result.returncode==0,result.returncode
    def uninstall():
        exe=target/'app/Uninstall.exe'
        if exe.is_file():subprocess.run([exe,'/S'],check=True,timeout=60,creationflags=subprocess.CREATE_NO_WINDOW)
        deadline=time.monotonic()+30
        while installed() and time.monotonic()<deadline:time.sleep(.1)
        assert not installed() and not shortcut.exists()
    checks=[]
    try:
        install();assert (target/'app/FlameSense.exe').is_file();checks.append('first install')
        (target/'app/user-note.txt').write_text('preserve')
        (target/'.incoming').mkdir();(target/'.incoming/interrupted.txt').write_text('preserve incoming')
        install()
        assert any((p/'interrupted.txt').is_file() for p in target.glob('recovery-incoming-*'))
        assert any((p/'user-note.txt').is_file() for p in target.glob('retained-previous-*'))
        checks.append('interrupted incoming and unknown files retained')
        install();checks.append('subsequent upgrade is not blocked')
        old=(target/'app').resolve();previous=(target/'.previous').resolve()
        assert old.is_relative_to(root) and previous.is_relative_to(root)
        old.rename(previous)
        install();assert (target/'app/FlameSense.exe').is_file();checks.append('previous version recovered when app is absent')
        (root/'project.db').write_text('independent project')
        uninstall();assert (root/'project.db').read_text()=='independent project';checks.append('uninstall preserves independent data')
        result=dict(passed=len(checks),checks=checks,product=product,test_directory=str(root))
        out=app/'.runtime/installer-recovery';out.mkdir(exist_ok=True)
        (out/f'{token}.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
    finally:
        if installed():uninstall()


if __name__=='__main__':main()
