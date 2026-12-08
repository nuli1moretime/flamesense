# 文件职责：验证导出、AI 助手、概览和任务布局，并检查迟到的发送预览。
"""Matte theme QA on an isolated project/browser, never user project data."""
from pathlib import Path
from phase2_ui_check import main, wait_for
from phase5_ui_check import phase_five


def theme_check(api, session, output, checks):
    phase_five(api, session, output, checks)
    evaluate=session.evaluate
    session.call('Emulation.setDeviceMetricsOverride',{'width':1680,'height':1000,'deviceScaleFactor':1,'mobile':False})
    evaluate("document.querySelector('.rail-item[title=导出]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.export-page')"))
    assert evaluate("document.querySelector('.rail-item[aria-current=page]').title==='导出'")
    assert evaluate("getComputedStyle(document.body).getPropertyValue('--bg').trim()==='#0f0f11'")
    assert evaluate("getComputedStyle(document.querySelector('.export-page')).backgroundImage==='none'")
    assert evaluate("[...document.querySelectorAll('.export-page button')].find(n=>n.textContent==='导出 0 个视频').disabled")
    evaluate("document.querySelector('.export-media-option input').click()")
    assert evaluate("[...document.querySelectorAll('.export-page button')].some(n=>n.textContent==='导出 1 个视频'&&!n.disabled)")
    session.screenshot(Path(output)/'theme-export.png')
    evaluate("document.documentElement.style.filter='grayscale(1)'")
    session.screenshot(Path(output)/'theme-export-gray.png')
    evaluate("document.documentElement.style.filter=''")
    checks.append('neutral theme, accessible navigation selection, export controls and grayscale hierarchy')
    session.call('Emulation.setDeviceMetricsOverride',{'width':550,'height':900,'deviceScaleFactor':1,'mobile':False})
    assert evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth")
    assert evaluate("!document.querySelector('.chat-panel')")
    evaluate("document.querySelector('.rail-item[title=\"AI 助手\"]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.assistant-workspace')"))
    assert evaluate("document.querySelector('.chat-panel textarea').getBoundingClientRect().width>250")
    session.screenshot(Path(output)/'theme-export-narrow.png')
    assert evaluate('window.__uiErrors')==[]
    checks.append('export and AI assistant remain usable at 550px without page overflow or console errors')
    session.call('Emulation.setDeviceMetricsOverride',{'width':1680,'height':1000,'deviceScaleFactor':1,'mobile':False})
    evaluate("document.querySelector('.assistant-context input').click()")
    assert evaluate("document.querySelector('.assistant-context summary').textContent.includes('1 条')")
    # Hold the preview response while the user changes the selected context.
    # Intercept only the draft request, so no real provider or task is contacted.
    evaluate("""window.__originalFetch=window.fetch;
      window.fetch=(url,options)=>String(url).endsWith('/chat/preview')
        ? new Promise(resolve=>{window.__finishPreview=()=>resolve(new Response(
            JSON.stringify({draft_id:'delayed',endpoint:'https://example.invalid',model:'test',prompt:'旧关联视频'}),
            {headers:{'Content-Type':'application/json'}}));}) : window.__originalFetch(url,options);
      document.querySelector('.chat-panel textarea').focus();""")
    session.call('Input.insertText', {'text': '检查关联视频'})
    evaluate("document.querySelector('.chat-panel button').click()")
    wait_for(lambda:evaluate("typeof window.__finishPreview==='function'"))
    evaluate("document.querySelector('.assistant-context input').click();window.__finishPreview()")
    wait_for(lambda:evaluate("!document.querySelector('.chat-panel textarea').disabled"))
    assert evaluate("!document.querySelector('.chat-preview') && document.querySelector('.chat-panel textarea').value==='检查关联视频'")
    evaluate("window.fetch=window.__originalFetch;document.querySelector('.assistant-context input').click()")
    checks.append('late chat preview is hidden after context changes and preserves the question')
    session.screenshot(Path(output)/'workflow-assistant.png')
    assert evaluate("document.querySelector('.tasks-active .stage').getBoundingClientRect().height>600")
    evaluate("[...document.querySelectorAll('.assistant-workspace button')].find(n=>n.textContent==='服务与 API Key 设置').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.ai-settings input[aria-label=服务地址]')"))
    assert evaluate("!document.querySelector('.system-settings .cloud-candidate-list')")
    session.screenshot(Path(output)/'workflow-settings.png')
    evaluate("document.querySelector('.modal-head button[title=关闭]').click()")
    evaluate("document.querySelector('.rail-item[title=导出]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.export-page select[aria-label=导出范围]')"))
    assert evaluate("!document.querySelector('.export-media-option input').checked")
    assert evaluate("document.querySelector('select[aria-label=导出分析记录范围]').value==='latest'")
    session.screenshot(Path(output)/'workflow-export.png')
    checks.append('assistant context is independent of export selection, settings open in place, export defaults to latest run')
    evaluate("document.querySelector('.rail-item[title=概览]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.overview')"))
    assert evaluate("getComputedStyle(document.querySelector('.dock')).display==='none'")
    assert evaluate("!document.querySelector('.phase-list') && !!document.querySelector('.project-progress')")
    session.screenshot(Path(output)/'workflow-overview.png')
    evaluate("document.querySelector('.rail-item[title=任务]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.task-list')"))
    wait_for(lambda:evaluate("document.querySelectorAll('.task-completed').length>0"))
    assert evaluate("document.querySelector('.task-center-body').getBoundingClientRect().height>500")
    assert evaluate("[...document.querySelectorAll('.task-completed')].every(n=>!n.querySelector('progress')&&!!n.querySelector('.task-identification'))")
    session.screenshot(Path(output)/'workflow-tasks.png')
    evaluate("[...document.querySelectorAll('.media-row')].find(n=>n.textContent.includes('event-evidence-demo')).click()")
    wait_for(lambda:evaluate("!!document.querySelector('video')"))
    evaluate("document.querySelector('.rail-item[title=事件]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.event-row button')"))
    evaluate("document.querySelector('.event-row button').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.replay-event')"))
    assert evaluate("getComputedStyle(document.querySelector('.sidebar')).display==='none'")
    evaluate("document.querySelector('.replay-event').click()")
    wait_for(lambda:evaluate("!document.querySelector('video').paused"))
    session.screenshot(Path(output)/'workflow-review.png')
    assert evaluate('window.__uiErrors')==[]
    checks.append('overview hides empty dock, completed tasks compact with IDs, review hides media tree and returns to selected event')


if __name__=='__main__': main(theme_check)
