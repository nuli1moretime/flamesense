# 文件职责：验证定向导入和批量分组，等待界面与服务端完成后再操作。
"""Directed import, atomic multi-selection moves and compact overview QA."""
import json
import shutil
from pathlib import Path
from phase2_ui_check import main, wait_for
from media_settings_ui_check import management_check


def bulk_check(api,session,output,checks):
    management_check(api,session,output,checks)
    evaluate=session.evaluate
    groups=[api.post('/api/groups',json={'name':name}).json() for name in ('定向导入组','批量移动组')]
    conditions=[api.post('/api/conditions',json={'group_id':g['id'],'name':g['name']+'工况'}).json() for g in groups]
    folder=Path(output)/'定向导入测试';folder.mkdir()
    for name in ('定向视频一.mp4','定向视频二.mp4'):
        shutil.copy2(Path(output)/'clip-6.mp4',folder/name)
    evaluate('location.reload()')
    wait_for(lambda:evaluate("!!document.querySelector('.overview .summary-metric')"))
    evaluate("const qaStyle=document.createElement('style');qaStyle.textContent='*,*::before,*::after{animation:none!important;transition:none!important}';document.head.append(qaStyle)")
    def capture(name):
        evaluate("document.querySelectorAll('.toast-close').forEach(n=>n.click())")
        session.screenshot(Path(output)/name)
    def select(selector,value):
        evaluate(f"(() => {{const n=document.querySelector({json.dumps(selector)});n.value={json.dumps(value)};n.dispatchEvent(new Event('change',{{bubbles:true}}));}})()")
    def click(text,scope='.modal'):
        expression=f"[...document.querySelectorAll({json.dumps(scope+' button')})].find(n=>n.textContent.trim()==={json.dumps(text)})"
        wait_for(lambda:evaluate(expression+'?.disabled===false'))
        evaluate(expression+'.click()')
    assert evaluate("!document.querySelector('.overview-actions') && document.querySelectorAll('.summary-metric').length===3")
    assert evaluate("[...document.querySelectorAll('.project-next-list>div')].every(n=>!n.querySelector(':scope>span'))")
    assert evaluate("[...document.querySelectorAll('.status-action')].every(n=>n.textContent.length===3)")
    assert evaluate("[...document.querySelectorAll('.media-more')].every(n=>{const a=n.getBoundingClientRect(),b=n.querySelector('svg').getBoundingClientRect();return a.width===24&&Math.abs(a.left+a.width/2-b.left-b.width/2)<1&&Math.abs(a.top+a.height/2-b.top-b.height/2)<1;})")
    capture('bulk-overview.png')
    checks.append('overview removes duplicate actions, separates three summary cards and uses three-character colored status actions; compact SVG dots are centered')
    evaluate("document.querySelector('.titlebar-right .primary').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.picker-destination')"))
    evaluate(f"""(() => {{
        const form = document.querySelector('.picker-address');
        const input = form.querySelector('input');
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, {json.dumps(str(folder))});
        input.dispatchEvent(new Event('input', {{bubbles:true}}));
        form.requestSubmit();
    }})()""")
    wait_for(lambda:evaluate("document.querySelectorAll('.picker-file').length===2"))
    evaluate("document.querySelectorAll('.picker-file input').forEach(n=>n.click())")
    select('[aria-label=导入实验组]',groups[0]['id']);select('[aria-label=导入工况]',conditions[0]['id'])
    select('[aria-label=导入实验组]',groups[1]['id'])
    assert evaluate("document.querySelector('[aria-label=导入工况]').value===''")
    select('[aria-label=导入实验组]',groups[0]['id']);select('[aria-label=导入工况]',conditions[0]['id'])
    capture('bulk-directed-import.png')
    evaluate("document.querySelector('.modal-foot .primary').click()")
    def imported():return [m for m in api.get('/api/media').json() if m['file_path'] in {str(folder/'定向视频一.mp4'),str(folder/'定向视频二.mp4')}]
    wait_for(lambda:len(imported())==2)
    assert all(m['group_id']==groups[0]['id'] and m['condition_id']==conditions[0]['id'] for m in imported())
    wait_for(lambda:evaluate("document.querySelector('.modal')?.getAttribute('aria-label')==='导入结果'"))
    click('完成')
    checks.append('two real local videos import directly into chosen group/condition; changing destination clears the previous condition')
    def open_batch():
        wait_for(lambda:evaluate("!document.querySelector('.modal') && document.querySelector('.batch-select-toggle')?.getAttribute('aria-pressed')==='false'"))
        evaluate("document.querySelector('.batch-select-toggle').click()")
        wait_for(lambda:evaluate("!!document.querySelector('.media-batch-check')"))
        for m in imported():evaluate(f"document.querySelector('.media-row[data-media-id={json.dumps(m['id'])}]').closest('.media-item').querySelector('input').click()")
        assert evaluate("document.querySelector('.batch-media-toolbar').textContent.includes('已选 2') && !!document.querySelector('.overview')")
        click('移动分组','.batch-media-toolbar')
        wait_for(lambda:evaluate("document.querySelector('.modal')?.getAttribute('aria-label')==='批量调整分组'"))
        assert evaluate("document.querySelector('.modal-foot .primary').disabled")
    open_batch()
    select('[aria-label=批量实验组]',groups[1]['id']);select('[aria-label=批量工况]',conditions[1]['id'])
    capture('bulk-move-dialog.png')
    click('移动 2 个视频')
    wait_for(lambda:all(m['group_id']==groups[1]['id'] and m['condition_id']==conditions[1]['id'] for m in imported()))
    wait_for(lambda:evaluate("document.querySelector('.batch-select-toggle')?.getAttribute('aria-pressed')==='false'"))
    open_batch();select('[aria-label=批量实验组]','');click('移动 2 个视频')
    wait_for(lambda:all(m['group_id'] is None and m['condition_id'] is None for m in imported()))
    checks.append('multi-selection moves two videos together into a new group/condition and back to unassigned, then clears the selection')
    # If a target disappears after it was selected, preserve the selection and dialog.
    open_batch();select('[aria-label=批量实验组]',groups[1]['id'])
    api.delete('/api/groups/'+groups[1]['id']).raise_for_status()
    click('移动 2 个视频')
    wait_for(lambda:evaluate("document.querySelector('.modal [role=alert]')?.textContent.includes('实验组不存在')"))
    assert all(m['group_id'] is None for m in imported())
    assert evaluate("!document.querySelector('.modal-foot .primary').disabled")
    click('取消');assert evaluate("document.querySelectorAll('.media-batch-check:checked').length===2")
    checks.append('failed batch assignment leaves both records unchanged and keeps the selected videos available to retry')
    evaluate("document.querySelector('.batch-select-toggle').click()")
    session.call('Emulation.setDeviceMetricsOverride',{'width':550,'height':900,'deviceScaleFactor':1,'mobile':False})
    assert evaluate('document.documentElement.scrollWidth<=innerWidth')
    capture('bulk-overview-narrow.png')
    assert evaluate('window.__uiErrors')==[]


if __name__=='__main__':main(bulk_check)
