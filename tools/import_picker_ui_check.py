# 文件职责：验证本地目录浏览、跨目录选择及视频导入。
"""Real browser regression for immediate, multi-file local import selection."""
import json
import shutil
from pathlib import Path

from phase2_ui_check import main,wait_for
from phase4_ui_check import stage_four


def picker_check(api,session,output,checks):
    stage_four(api,session,output,checks)
    folder=Path(output)/'本地视频选择测试'
    folder.mkdir()
    (folder/'子文件夹').mkdir()
    shutil.copy2(Path(output)/'event-evidence-demo.mp4',folder/'实验一.mp4')
    shutil.copy2(Path(output)/'clip-6.mp4',folder/'子文件夹'/'实验二.mp4')
    (folder/'说明.txt').write_text('only videos are listed',encoding='utf-8')
    evaluate=session.evaluate
    evaluate("document.querySelector('.titlebar-right .primary').click()")
    # Modal must render immediately without awaiting an OS dialog process.
    wait_for(lambda:evaluate("!!document.querySelector('.local-video-picker')"),timeout=2)
    wait_for(lambda:evaluate("document.querySelectorAll('.picker-locations button').length>0"))
    checks.append('import opens local file browser immediately even with native dialogs disabled')
    def address(path):
        evaluate("document.querySelector('.picker-address input').focus();document.querySelector('.picker-address input').select()")
        session.call('Input.insertText',{'text':str(path)})
        evaluate("document.querySelector('.picker-address').requestSubmit()")
    address(folder)
    wait_for(lambda:evaluate("!!document.querySelector('.picker-file') && document.querySelector('.picker-file').textContent.includes('实验一')"))
    assert '说明.txt' not in evaluate("document.querySelector('.picker-files').textContent")
    evaluate("document.querySelector('.picker-file input').click();document.querySelector('.picker-directory').click()")
    wait_for(lambda:evaluate("document.querySelector('.picker-file')?.textContent.includes('实验二')"))
    evaluate("document.querySelector('.picker-file input').click()")
    assert '已选 2' in evaluate("document.querySelector('.picker-count').textContent")
    checks.append('folder navigation and cross-folder multi-selection preserve original video paths')
    address(folder/'不存在')
    wait_for(lambda:evaluate("document.querySelector('.local-video-picker [role=alert]')?.textContent.includes('不存在')"))
    assert evaluate("document.querySelectorAll('.picker-file').length===0 && document.querySelectorAll('.picker-selected button').length===2")
    address(folder)
    wait_for(lambda:evaluate("!!document.querySelector('.picker-file')"))
    checks.append('missing folder shows an error without stale entries or lost selections')
    session.screenshot(Path(output)/'local-picker.png')
    evaluate("[...document.querySelectorAll('.modal-foot .primary')].find(n=>n.textContent.includes('导入所选')).click()")
    wait_for(lambda:len(api.get('/api/media').json())==5)
    wait_for(lambda:evaluate("document.querySelector('[role=dialog]')?.getAttribute('aria-label')==='导入结果'"))
    paths={row['file_path'] for row in api.get('/api/media').json()}
    assert str(folder/'实验一.mp4') in paths and str(folder/'子文件夹'/'实验二.mp4') in paths
    assert evaluate('window.__uiErrors')==[]
    checks.append('selected videos import successfully with existing result report and no browser errors')


if __name__=='__main__':main(picker_check)
