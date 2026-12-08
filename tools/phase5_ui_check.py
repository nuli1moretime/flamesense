# 文件职责：验证任务中心、批量分析及云端确认流程。
"""Isolated real-browser phase-five acceptance; never contacts cloud services."""
import json
from pathlib import Path
from phase2_ui_check import main, wait_for
from workbench_ui_check import workbench_check


def phase_five(api,session,output,checks):
    workbench_check(api,session,output,checks)
    evaluate=session.evaluate
    evaluate("document.querySelector('.rail-item[title=任务]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.task-center')"))
    assert evaluate("document.querySelector('.task-center').textContent.includes('任务记录') && !document.querySelector('[role=dialog]')")
    checks.append('task rail opens a real task center with existing analysis/event/proxy records')
    evaluate("[...document.querySelectorAll('.task-center-head button')].find(n=>n.textContent==='批量分析').click()")
    evaluate("[...document.querySelectorAll('.task-media-list label')].find(n=>n.textContent.includes('event-evidence-demo')).querySelector('input').click()")
    evaluate("[...document.querySelectorAll('.task-batch input[type=checkbox]')].find(n=>n.parentElement.textContent.includes('变化时加密采样')).click()")
    evaluate("[...document.querySelectorAll('.task-batch button')].find(n=>n.textContent==='检查所选视频').click()")
    wait_for(lambda:evaluate("document.querySelector('.preflight-results')?.textContent.includes('可以分析')"))
    wait_for(lambda:evaluate("[...document.querySelectorAll('.task-batch button')].find(n=>n.textContent==='加入批量队列')?.disabled===false"))
    evaluate("[...document.querySelectorAll('.task-batch button')].find(n=>n.textContent==='加入批量队列').click()")
    wait_for(lambda:any(item['task_type']=='batch' for item in api.get('/api/tasks').json()))
    def batch_done():
        items=api.get('/api/tasks').json()
        batches=[item for item in items if item['task_type']=='batch']
        return bool(batches and batches[0]['status']=='completed')
    wait_for(batch_done)
    items=api.get('/api/tasks').json();parent=next(item for item in items if item['task_type']=='batch')
    children=[item for item in items if item['parent_task_id']==parent['id']]
    assert {item['task_type'] for item in children}=={'analysis','events'}
    assert all(item['status']=='completed' for item in children),children
    session.screenshot(Path(output)/'phase5-tasks.png')
    checks.append('UI preflight starts adaptive batch analysis and dependent event detection in durable separate child tasks')
    response=api.put('/api/cloud/config',json={'config':{'mode':'laboratory','endpoint':'https://example.invalid/v1/chat/completions','model':'test-only-no-upload','budget':0,'reserve_per_call':1,'max_images':2}})
    assert response.status_code==200,response.text
    evaluate("[...document.querySelectorAll('.task-center-head button')].find(n=>n.textContent==='事件云端描述').click()")
    wait_for(lambda:evaluate("document.querySelectorAll('.cloud-candidate-list input').length>0"))
    evaluate("document.querySelector('.cloud-candidate-list input').click()")
    evaluate("[...document.querySelectorAll('.cloud-settings button')].find(n=>n.textContent==='生成发送预览').click()")
    wait_for(lambda:evaluate("document.querySelectorAll('.cloud-preview img').length===2"))
    assert evaluate("[...document.querySelectorAll('.modal button')].find(n=>n.textContent==='确认发送').disabled")
    assert evaluate("document.querySelector('.cloud-preview').textContent.includes('example.invalid')")
    session.screenshot(Path(output)/'phase5-cloud-preview.png')
    evaluate("document.querySelector('.cloud-preview input[type=checkbox]').click()")
    evaluate("[...document.querySelectorAll('.modal button')].find(n=>n.textContent==='确认发送').click()")
    wait_for(lambda:any(item['task_type']=='cloud' and item['status']=='waiting' for item in api.get('/api/tasks').json()))
    assert api.get('/api/cloud/config').json()['calls_used']==0
    checks.append('cloud preview shows exact evidence and recipient, requires confirmation and waits without any network call when budget is zero')
    session.call('Emulation.setDeviceMetricsOverride',{'width':500,'height':900,'deviceScaleFactor':1,'mobile':False})
    assert evaluate('document.documentElement.scrollWidth<=document.documentElement.clientWidth')
    assert evaluate("document.querySelector('.task-center').getBoundingClientRect().width>300")
    assert evaluate('window.__uiErrors')==[]
    session.screenshot(Path(output)/'phase5-narrow.png')
    checks.append('task center fits narrow workspaces without overflow or browser errors')


if __name__=='__main__':main(phase_five)
