# 文件职责：验证素材右键菜单、分组、设置及窄屏布局。
"""Real isolated browser checks for material menus, grouping and shared settings."""
import json
from pathlib import Path
from phase2_ui_check import main, wait_for
from workflow_revision_ui_check import revision_check


def management_check(api,session,output,checks):
    revision_check(api,session,output,checks)
    evaluate=session.evaluate
    api.post('/api/project/open',json={'path':str(Path(output)/'project')}).raise_for_status()
    group_a=api.post('/api/groups',json={'name':'分组回归 A'}).json()
    group_b=api.post('/api/groups',json={'name':'分组回归 B'}).json()
    condition_a=api.post('/api/conditions',json={'group_id':group_a['id'],'name':'工况 A'}).json()
    condition_b=api.post('/api/conditions',json={'group_id':group_b['id'],'name':'工况 B'}).json()
    asset=next(item for item in api.get('/api/media').json() if item['display_name']=='clip-6')
    row=f'.media-row[data-media-id="{asset["id"]}"]'
    evaluate('location.reload()')
    wait_for(lambda:evaluate(f"!!document.querySelector({json.dumps(row)})"))
    evaluate("const qaStyle=document.createElement('style');qaStyle.textContent='*,*::before,*::after{animation:none!important;transition:none!important}';document.head.append(qaStyle)")
    def capture(name):
        evaluate("document.querySelectorAll('.toast-close').forEach(n=>n.click())")
        session.screenshot(Path(output)/name)
    def item():return next((m for m in api.get('/api/media').json() if m['id']==asset['id']),None)
    def click(text,scope='.modal'):
        expression=f"[...document.querySelectorAll({json.dumps(scope+' button')})].find(n=>n.textContent.trim()==={json.dumps(text)})"
        wait_for(lambda:evaluate(expression+'?.disabled===false'))
        evaluate(expression+'.click()')
    def select(selector,value):
        evaluate(f"(() => {{const n=document.querySelector({json.dumps(selector)});n.value={json.dumps(value)};n.dispatchEvent(new Event('change',{{bubbles:true}}));}})()")
    def fill(selector,value):
        evaluate(f"(() => {{const n=document.querySelector({json.dumps(selector)});Object.getOwnPropertyDescriptor(n.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype,'value').set.call(n,{json.dumps(value)});n.dispatchEvent(new Event('input',{{bubbles:true}}));}})()")
    def context(action=None):
        wait_for(lambda:evaluate(f"!document.querySelector('[role=dialog]') && document.querySelector({json.dumps(row)})?.getBoundingClientRect().width>0"))
        position=evaluate(f"(() => {{const r=document.querySelector({json.dumps(row)}).getBoundingClientRect();return {{x:r.left+r.width/2,y:r.top+r.height/2}};}})()")
        session.call('Input.dispatchMouseEvent',{'type':'mousePressed',**position,'button':'right','clickCount':1})
        session.call('Input.dispatchMouseEvent',{'type':'mouseReleased',**position,'button':'right','clickCount':1})
        wait_for(lambda:evaluate("!!document.querySelector('.media-context-menu')"))
        if action:evaluate(f"document.querySelector('.media-context-menu [data-action={action}]').click()")
    def assign(group,condition=''):
        context('assign');wait_for(lambda:evaluate("!!document.querySelector('[aria-label=素材实验组]')"))
        select('[aria-label=素材实验组]',group)
        assert evaluate("document.querySelector('[aria-label=素材工况]').value===''")
        if condition:select('[aria-label=素材工况]',condition)
        click('保存分组')
        wait_for(lambda:item()['group_id']==(group or None) and item()['condition_id']==(condition or None))
        wait_for(lambda:evaluate("!document.querySelector('[role=dialog]')"))
    assign(group_a['id'],condition_a['id'])
    assign(group_b['id'],condition_b['id'])
    assign('')
    assert item()['file_path']==asset['file_path']
    checks.append('right-click moves unassigned video into group/condition, across groups and back without stale condition or source-path changes')
    context()
    capture('management-menu.png')
    evaluate("document.querySelector('.media-context-menu button').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))")
    assert evaluate("!document.querySelector('.media-context-menu')")
    evaluate(f"document.querySelector({json.dumps(row)}).dispatchEvent(new KeyboardEvent('keydown',{{key:'F10',shiftKey:true,bubbles:true}}))")
    wait_for(lambda:evaluate("!!document.querySelector('.media-context-menu')"))
    evaluate("document.querySelector('.media-context-menu button').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true}))")
    assert evaluate("document.activeElement.dataset.action==='assign'")
    evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))")
    evaluate(f"document.querySelector({json.dumps(row)}).dispatchEvent(new MouseEvent('contextmenu',{{clientX:innerWidth-2,clientY:innerHeight-2,bubbles:true,cancelable:true}}))")
    assert evaluate("(() => {const r=document.querySelector('.media-context-menu').getBoundingClientRect();return r.right<=innerWidth&&r.bottom<=innerHeight;})()")
    evaluate("document.querySelector('.media-context-menu [data-action=rename]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.modal input')"))
    fill('.modal input','素材分组回归')
    click('保存名称');wait_for(lambda:item()['display_name']=='素材分组回归')
    checks.append('material menu supports keyboard navigation, Escape, viewport edges and persisted rename')
    assert evaluate("[...document.querySelectorAll('.tree-action')].every(n=>{const r=n.getBoundingClientRect();return r.width===24&&r.height===24&&Number(n.querySelector('svg').getAttribute('width'))===14;})")
    evaluate(f"document.querySelector('.tree-group:has(.tree-label[title={json.dumps(group_a['name'])}]) .add-condition').click()")
    wait_for(lambda:evaluate("document.querySelector('.modal h2')?.textContent==='新建工况'"))
    fill('.modal input','新增工况');click('创建')
    wait_for(lambda:any(c['name']=='新增工况' for g in api.get('/api/groups').json() if g['id']==group_a['id'] for c in g['conditions']))
    assign(group_b['id'],condition_b['id'])
    evaluate(f"window.confirm=()=>true;document.querySelector('.tree-group:has(.tree-label[title={json.dumps(group_b['name'])}]) .remove-group').click()")
    wait_for(lambda:not any(g['id']==group_b['id'] for g in api.get('/api/groups').json()))
    wait_for(lambda:item()['group_id'] is None and item()['condition_id'] is None)
    capture('management-groups.png')
    checks.append('always-visible compact group actions create a condition and delete a group while preserving its video as unassigned')
    evaluate("document.querySelector('.rail-settings').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.system-settings')"))
    assert evaluate("document.querySelector('.settings-validation').textContent.includes('项目校验')")
    fill('[aria-label=设置项目名称]','设置回归项目')
    fill('[aria-label=设置项目备注]','通过设置修改项目备注')
    click('保存项目设置');wait_for(lambda:api.get('/api/project').json()['name']=='设置回归项目')
    click('重新校验');wait_for(lambda:evaluate("!document.querySelector('.settings-validation button').disabled"))
    capture('management-project-settings.png')
    evaluate("document.querySelector('#settings-tab-ai').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.ai-settings input[aria-label=服务地址]')"))
    fill('[aria-label=服务地址]','https://example.invalid/v1/chat/completions')
    fill('[aria-label=模型名称]','settings-test-no-call')
    click('保存 AI 设置');wait_for(lambda:api.get('/api/cloud/config').json()['config']['model']=='settings-test-no-call')
    assert api.get('/api/cloud/config').json()['calls_used']==0
    capture('management-ai-settings.png')
    evaluate("document.querySelector('.modal-head button[title=关闭]').click()")
    assert evaluate("!document.querySelector('.overview').textContent.includes('接下来处理什么')&&!document.querySelector('.overview').textContent.includes('存储位置')&&!document.querySelector('.overview').textContent.includes('项目校验')")
    capture('management-overview.png')
    evaluate("document.querySelector('.rail-item[title=\"AI 助手\"]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.chat-panel textarea')"))
    fill('.chat-panel textarea','暂存问题')
    click('服务与 API Key 设置','.assistant-workspace')
    wait_for(lambda:evaluate("document.querySelector('#settings-tab-ai')?.getAttribute('aria-selected')==='true'"))
    evaluate("document.querySelector('.modal-head button[title=关闭]').click()")
    assert evaluate("document.querySelector('.chat-panel textarea').value==='暂存问题'")
    checks.append('single settings modal edits project/API configuration locally, reruns validation and preserves assistant drafts without a cloud call')
    session.call('Emulation.setDeviceMetricsOverride',{'width':550,'height':900,'deviceScaleFactor':1,'mobile':False})
    evaluate("document.querySelector('.rail-settings').click()")
    assert evaluate("document.querySelector('.system-settings').getBoundingClientRect().width>400&&document.documentElement.scrollWidth<=innerWidth")
    capture('management-settings-narrow.png')
    evaluate("document.querySelector('.modal-head button[title=关闭]').click()")
    session.call('Emulation.setDeviceMetricsOverride',{'width':1680,'height':1000,'deviceScaleFactor':1,'mobile':False})
    evaluate("document.querySelector('.rail-item[title=概览]').click()")
    context('remove');click('取消');assert item() is not None
    context('remove');click('确认移除')
    wait_for(lambda:item() is None)
    assert Path(asset['file_path']).is_file()
    assert evaluate('window.__uiErrors')==[]
    checks.append('settings fits narrow screens; menu removal requires confirmation and preserves the original file')


if __name__=='__main__':main(management_check)
