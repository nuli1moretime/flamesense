"""在无头 Edge 与隔离后端验证新电脑首次配置及全局资源设置。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
import uuid
import httpx
from phase2_ui_check import free_port,wait_for
from ui_probe import Session


def main():
    app=Path(__file__).resolve().parents[1]
    out=app/'.runtime/resource-ui'/uuid.uuid4().hex[:8];out.mkdir(parents=True)
    port,cdp=free_port(),free_port();base=f'http://127.0.0.1:{port}';token=uuid.uuid4().hex
    env=dict(os.environ,FLAMESENSE_HOME=str(out/'home'),FLAMESENSE_RUNTIME_DIR=str(out),FLAMESENSE_FLAMESEG_DIR=str(out/'no-external'),
        FLAMESENSE_RESOURCE_DIR=str(out/'resources'),FLAMESENSE_TOKEN=token,FLAMESENSE_DISABLE_DIALOGS='1',
        PYTHONPATH=os.pathsep.join([str(app/'vendor/python'),str(app/'backend')]))
    # 测试需要修改目录验证边界，不固定 RESOURCE_DIR；HOME 已完全隔离。
    env.pop('FLAMESENSE_RESOURCE_DIR');env.pop('FLAMESENSE_SEGMENTER',None)
    processes=[];session=None;checks=[]
    with (out/'backend.log').open('w',encoding='utf-8') as log,(out/'edge.log').open('w') as edge_log:
        try:
            processes.append(subprocess.Popen([sys.executable,'-m','app.main','--port',str(port),'--no-write-runtime'],env=env,cwd=app/'backend',stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
            with httpx.Client(base_url=base,headers={'X-Flame-Token':token},trust_env=False,timeout=45) as api:
                wait_for(lambda:api.get('/api/health').status_code==200)
                edge=Path(os.environ.get('ProgramFiles(x86)',r'C:\Program Files (x86)'))/'Microsoft/Edge/Application/msedge.exe'
                processes.append(subprocess.Popen([edge,'--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check',f'--remote-debugging-port={cdp}',f'--user-data-dir={out/"edge-profile"}','--window-size=1440,1000',base],stdout=edge_log,stderr=edge_log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
                def page():
                    with urllib.request.urlopen(f'http://127.0.0.1:{cdp}/json',timeout=2) as f:
                        return next(p for p in json.load(f) if p.get('type')=='page' and base in p.get('url',''))
                session=Session(wait_for(page)['webSocketDebuggerUrl']);session.call('Runtime.enable');session.call('Page.enable')
                session.call('Page.addScriptToEvaluateOnNewDocument',{'source':"window.__uiErrors=[];addEventListener('error',e=>__uiErrors.push(e.message));addEventListener('unhandledrejection',e=>__uiErrors.push(String(e.reason)))"})
                session.call('Page.reload');evaluate=session.evaluate
                wait_for(lambda:evaluate("document.querySelectorAll('.resource-model').length===4"),timeout=60)
                assert evaluate("document.querySelector('.setup-footer .primary').disabled")
                assert evaluate("document.querySelector('.setup-footer').getBoundingClientRect().bottom<=document.querySelector('.modal').getBoundingClientRect().bottom")
                checks.append('Fresh install opens resource setup; four uninstalled models and completion gating')
                draft=str(out/'chosen-resources')
                evaluate("document.querySelector('.resource-path input').focus();document.querySelector('.resource-path input').select()")
                session.call('Input.insertText',{'text':draft})
                evaluate("(()=>{const s=document.querySelector('.resource-settings select');s.value='cpu';s.dispatchEvent(new Event('change',{bubbles:true}));})()")
                wait_for(lambda:api.get('/api/system/resources').json()['device']=='cpu')
                assert evaluate("document.querySelector('.resource-path input').value")==draft
                assert evaluate("[...document.querySelectorAll('.resource-model button')].every(button=>button.disabled)")
                evaluate("[...document.querySelectorAll('.resource-actions button')].find(button=>button.textContent==='取消更改').click()")
                checks.append('Device changes preserve the storage draft; installation waits for applying the directory')
                session.screenshot(out/'first-setup.png');checks.append('CPU preference saves without a project')
                evaluate("document.querySelector('.setup-footer .btn').click()")
                wait_for(lambda:evaluate("!document.querySelector('.modal')"))
                assert api.get('/api/system/resources').json()['setup_seen']
                checks.append('Deferred setup persists and returns to welcome')
                evaluate("document.querySelector('.welcome-top .btn').click()")
                wait_for(lambda:evaluate("document.querySelectorAll('.resource-model').length===4"))
                evaluate("document.querySelectorAll('.resource-dialog-tabs button')[1].click()")
                wait_for(lambda:evaluate("document.querySelectorAll('.resource-storage-grid > div').length===5"))
                session.screenshot(out/'welcome-storage.png');checks.append('Welcome settings exposes storage usage and directory controls')
                evaluate("document.querySelector('.modal-head .icon-button').click()")
                project=out/'project';api.post('/api/project/create',json={'name':'资源界面验证','path':str(project)}).raise_for_status()
                session.call('Page.reload');wait_for(lambda:evaluate("!!document.querySelector('.rail-settings')"))
                evaluate("document.querySelector('.rail-settings').click()")
                wait_for(lambda:evaluate("!!document.querySelector('#settings-tab-storage')"))
                evaluate("document.querySelector('#settings-tab-storage').click()")
                wait_for(lambda:evaluate("!!document.querySelector('#settings-panel-storage .resource-path input')"))
                before=api.get('/api/system/resources').json()['root']
                evaluate("window.confirm=()=>true;document.querySelector('#settings-panel-storage .resource-path input').focus();document.querySelector('#settings-panel-storage .resource-path input').select()")
                session.call('Input.insertText',{'text':str(project)})
                evaluate("document.querySelector('#settings-panel-storage .resource-actions .btn').click()")
                wait_for(lambda:evaluate("!!document.querySelector('#settings-panel-storage .resource-operation.has-error')"),timeout=30)
                assert api.get('/api/system/resources').json()['root']==before
                session.screenshot(out/'storage-validation.png');checks.append('Migration rejects project folder and preserves current resource directory')
                evaluate("document.querySelector('#settings-tab-diagnostics').click()")
                wait_for(lambda:evaluate("document.querySelector('#settings-panel-diagnostics').textContent.includes('导出诊断包')"))
                checks.append('Project settings exposes diagnostic export')
                evaluate("document.querySelector('#settings-tab-segmentation').click()")
                wait_for(lambda:evaluate("document.querySelectorAll('#settings-panel-segmentation .resource-model').length===4"))
                assert evaluate("[...document.querySelectorAll('#settings-panel-segmentation .resource-model')].every(m=>m.textContent.includes('安装'))")
                session.screenshot(out/'model-management.png');checks.append('Segmentation settings exposes four independent model installers')
                assert evaluate('window.__uiErrors')==[]
                assert evaluate("document.querySelector('.modal').scrollWidth<=document.querySelector('.modal').clientWidth+1")
                checks.append('No unhandled browser errors or horizontal modal overflow')
                result=dict(passed=len(checks),checks=checks,output=str(out));(out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
        except Exception:
            if session:
                try:session.screenshot(out/'failure.png')
                except Exception:pass
            raise
        finally:
            if session:session.ws.close()
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=5)
                    except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)


if __name__=='__main__':main()
