# 文件职责：通过界面核验分析、几何、标定、曲线和分析记录的删除入口。
"""Stage-three real UI acceptance, extending the stage-two isolated fixture."""

import json
from pathlib import Path

from phase2_ui_check import main, wait_for


def stage_three(api, session, output, checks):
    evaluate = session.evaluate
    def click_button(label):
        text=json.dumps(label,ensure_ascii=False)
        wait_for(lambda:evaluate(f"[...document.querySelectorAll('.analysis-panel button')].find(n=>n.textContent==={text})?.disabled===false"))
        evaluate(f"[...document.querySelectorAll('.analysis-panel button')].find(n=>n.textContent==={text}).click()")
    def fill(label,value):
        selector=json.dumps(label,ensure_ascii=False)
        evaluate(f"[...document.querySelectorAll('.analysis-panel label')].find(n=>n.textContent.includes({selector})).querySelector('input').focus();[...document.querySelectorAll('.analysis-panel label')].find(n=>n.textContent.includes({selector})).querySelector('input').select()")
        session.call('Input.insertText',{'text':str(value)})
    evaluate("[...document.querySelectorAll('.rail-item')].find(n=>n.textContent.includes('分析')).click()")
    wait_for(lambda:evaluate("!!document.querySelector('.analysis-panel input[type=number]')"))
    assert evaluate("!!document.querySelector('.analysis-overlay') && !!document.querySelector('.analysis-still')")
    checks.append("stage-three analysis panel and original-coordinate still frame")
    # 未编辑时收起保存按钮，编辑并保存后再次收起。
    has_save = "[...document.querySelectorAll('.analysis-footer button')].some(n=>n.textContent==='保存设置')"
    assert not evaluate(has_save)
    fill('点火时间（秒）',0.1)
    click_button('保存设置')
    media=api.get('/api/media').json()[0]
    root=f"/api/media/{media['id']}/analysis"
    wait_for(lambda:api.get(root+'/config').json()['saved'])
    wait_for(lambda:not evaluate(has_save))
    assert api.get(root+'/config').json()['config']['calibration'] is None
    checks.append("geometry saves without inventing physical calibration")
    evaluate("document.querySelector('.image-toolbar .trial-frame-button').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.video-stage [role=status].analysis-mode-tip')"))
    click_button('结果')
    assert not evaluate("!!document.querySelector('.analysis-sample')")
    evaluate("document.querySelector('.image-toolbar .trial-frame-button').click()")
    click_button('设置')
    checks.append("real single-frame segmentation preview")
    # Exercise geometric endpoint dragging in screen coordinates, not just API writes.
    click_button('轴线')
    position=evaluate("(() => {const r=document.querySelector('.analysis-overlay').getBoundingClientRect();return {x:r.left+r.width*.5,y:r.top+r.height*.85,w:r.width,h:r.height};})()")
    session.call('Input.dispatchMouseEvent',{'type':'mousePressed','x':position['x'],'y':position['y'],'button':'left','clickCount':1})
    session.call('Input.dispatchMouseEvent',{'type':'mouseMoved','x':position['x']+position['w']*.1,'y':position['y']-position['h']*.05,'button':'left'})
    session.call('Input.dispatchMouseEvent',{'type':'mouseReleased','x':position['x']+position['w']*.1,'y':position['y']-position['h']*.05,'button':'left','clickCount':1})
    evaluate("document.querySelector('.analysis-mode-tip button').click()")
    click_button('保存设置')
    wait_for(lambda:abs(api.get(root+'/config').json()['config']['axis_start']['x']-192)<2)
    checks.append("axis endpoint drag maps screen coordinates into original pixels")
    click_button('开始分析')
    wait_for(lambda:len(api.get(root+'/runs').json())>0)
    run=wait_for(lambda:(rows[0] if (rows:=api.get(root+'/runs').json())[0]['status'] not in ('running','cancelling') else None))
    assert run['status']=='completed',run
    wait_for(lambda:evaluate("document.querySelector('.analysis-run-select option:checked')?.textContent.includes('已完成')"))
    frames=api.get(root+f"/runs/{run['id']}/frames").json()
    assert frames and all(frame['unit']=='px' for frame in frames)
    evaluate("[...document.querySelectorAll('.dock-tab')].find(n=>n.textContent.includes('测量曲线')).click()")
    wait_for(lambda:evaluate("!!document.querySelector('.measurement-curves svg path')"))
    checks.append("asynchronous real analysis and pixel-unit curves")
    # 曲线仍可定位采样帧。分析记录旁的删除入口直接打开确认框，取消后保留记录。
    evaluate("(() => {const n=document.querySelector('.measurement-curves svg'),r=n.getBoundingClientRect();n.dispatchEvent(new MouseEvent('click',{clientX:r.left+r.width*.5,bubbles:true}));})()")
    wait_for(lambda:evaluate("!!document.querySelector('.analysis-sample')"))
    click_button('删除记录')
    wait_for(lambda:evaluate("document.querySelector('.modal-head')?.textContent.includes('删除分析记录')"))
    evaluate("[...document.querySelectorAll('.modal-foot button')].find(n=>n.textContent==='取消').click()")
    wait_for(lambda:evaluate("!document.querySelector('.modal')"))
    assert any(item['id']==run['id'] for item in api.get(root+'/runs').json())
    checks.append("analysis record has a direct delete action and cancelling preserves the record")
    # Check calibration form changes only a future run, never the old run's unit.
    click_button('设置')
    evaluate("document.querySelector('.analysis-panel input[type=checkbox]').click()")
    fill('图上长度（px）',100)
    fill('实际长度',10)
    click_button('开始分析')
    wait_for(lambda:len(api.get(root+'/runs').json())==2)
    physical=wait_for(lambda:(rows[0] if (rows:=api.get(root+'/runs').json())[0]['status']=='completed' else None))
    assert api.get(root+f"/runs/{physical['id']}/frames").json()[0]['unit']=='mm'
    assert api.get(root+f"/runs/{run['id']}/frames").json()[0]['unit']=='px'
    wait_for(lambda:evaluate("document.querySelector('.curve-toolbar span')?.textContent.startsWith('mm') && document.querySelector('.measurement-curves svg path:last-of-type')?.getAttribute('d')?.length>0"))
    click_button('设置')
    assert not evaluate(has_save)
    click_button('结果')
    checks.append("calibrated run produces millimetres while earlier run retains pixels")
    assert evaluate('window.__uiErrors')==[]
    assert evaluate('document.documentElement.scrollWidth<=document.documentElement.clientWidth')
    evaluate("document.querySelector('.analysis-panel .inspector-body').scrollTop=0;document.querySelectorAll('.toast button').forEach(n=>n.click())")
    session.screenshot(Path(output)/'analysis.png')
    checks.append("analysis UI has no uncaught errors or horizontal overflow")


if __name__=='__main__':
    main(stage_three)
