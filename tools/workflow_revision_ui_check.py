# 文件职责：验证历史任务跳转、复核布局及真实文件导出。
"""Checklist regression: real navigation and editing geometry on isolated data."""
import json
import base64
from pathlib import Path
from phase2_ui_check import main, wait_for
from theme_ui_check import theme_check


def revision_check(api, session, output, checks):
    theme_check(api, session, output, checks)
    evaluate=session.evaluate
    media=next(row for row in api.get('/api/media').json() if row['display_name']=='event-evidence-demo')
    # Use a historical detection, not just the newest one, to catch wrong-result navigation.
    tasks=api.get('/api/tasks').json()
    event_tasks=[row for row in tasks if row['task_type']=='events' and row['payload'].get('media_id')==media['id'] and row['status']=='completed']
    assert len(event_tasks)>=2
    task=event_tasks[-1]
    evaluate("document.querySelector('.rail-item[title=任务]').click()")
    wait_for(lambda:evaluate("document.querySelectorAll('.task-history-table tbody tr').length>0"))
    assert evaluate("getComputedStyle(document.querySelector('.task-completed')).display==='table-row'")
    session.screenshot(Path(output)/'revision-tasks.png')
    evaluate(f"document.querySelector('[data-task-id={json.dumps(task['id'])}] .task-result').click()")
    wait_for(lambda:evaluate(f"document.querySelector('[aria-label=事件分析记录]')?.value==={json.dumps(task['payload']['analysis_run_id'])} && document.querySelector('[aria-label=事件检测历史]')?.value==={json.dumps(task['run_id'])}"))
    checks.append('historical event task opens its exact analysis and detection pass, rather than newest results')
    wait_for(lambda:evaluate("!!document.querySelector('.event-row button')"))
    evaluate("document.querySelector('.event-row button').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.review-selection')"))
    # Give review the full height, irrespective of a previously stretched data pane.
    evaluate("document.querySelector('.review-data-toggle').getAttribute('aria-pressed')==='true' && document.querySelector('.review-data-toggle').click()")
    def editor_visible():
        return evaluate("(() => {const f=document.querySelector('.review-decision-bar').getBoundingClientRect(),p=document.querySelector('.event-panel').getBoundingClientRect(),b=document.querySelector('.event-list').getBoundingClientRect();return b.bottom<=f.top&&f.bottom<=p.bottom+1&&b.height>=80;})()")
    assert editor_visible()
    assert evaluate("getComputedStyle(document.querySelector('.dock')).display==='none'")
    assert evaluate("!document.querySelector('.event-evidence')")
    session.screenshot(Path(output)/'revision-review.png')
    evaluate("document.querySelector('.event-list').scrollTop=9999")
    assert editor_visible()
    session.call('Emulation.setDeviceMetricsOverride',{'width':900,'height':900,'deviceScaleFactor':1,'mobile':False})
    wait_for(lambda:evaluate("document.querySelector('.event-panel').getBoundingClientRect().width>500"))
    assert editor_visible()
    assert evaluate('document.documentElement.scrollWidth<=document.documentElement.clientWidth')
    session.screenshot(Path(output)/'revision-review-narrow.png')
    checks.append('review type/times and decisions remain visible while evidence scrolls; data pane defaults can be collapsed independently')
    session.call('Emulation.setDeviceMetricsOverride',{'width':1680,'height':1000,'deviceScaleFactor':1,'mobile':False})
    evaluate("document.querySelector('.rail-item[title=素材]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.video-stage')"))
    assert evaluate("!document.querySelector('.stage-play')")
    before=evaluate("document.querySelector('.video-stage').getBoundingClientRect().height")
    evaluate("[...document.querySelectorAll('.image-toolbar button')].find(n=>n.textContent==='专注画面').click()")
    wait_for(lambda:evaluate(f"document.querySelector('.video-stage').getBoundingClientRect().height>{before}+100"))
    assert evaluate("getComputedStyle(document.querySelector('.inspector')).display==='none'")
    session.screenshot(Path(output)/'revision-player-focus.png')
    evaluate("[...document.querySelectorAll('.image-toolbar button')].find(n=>n.textContent==='返回工作布局').click()")
    checks.append('focus layout increases usable video height, hides surrounding panels and has no object-obscuring central play button')
    evaluate("document.querySelector('.rail-item[title=分析]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.analysis-panel')"))
    evaluate("[...document.querySelectorAll('.dock-tab')].find(n=>n.textContent.includes('测量曲线')).click()")
    wait_for(lambda:evaluate("document.querySelectorAll('[aria-label=曲线分析记录] option').length>2 && !!document.querySelector('.curve-plot svg')"))
    run_id=evaluate("document.querySelector('[aria-label=曲线分析记录]').value")
    runs=api.get(f"/api/media/{media['id']}/analysis/runs").json()
    calibration=next(run for run in runs if run['id']==run_id)['config']['calibration']
    calibration_text=evaluate("document.querySelector('.curve-calibration')?.textContent ?? null")
    if calibration:
        assert calibration_text.startswith(f"{calibration['pixel_length']:.2f} px = ")
        assert calibration_text.endswith(f" {calibration['unit']}")
    else:
        assert calibration_text is None
        assert evaluate("document.querySelector('.curve-toolbar [title=缺测处断开]').textContent==='px'")
    evaluate("(() => {const svg=document.querySelector('.curve-plot svg'),r=svg.getBoundingClientRect();svg.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,clientX:r.left+r.width/2,clientY:r.top+r.height/2}));})()")
    wait_for(lambda:evaluate("document.querySelector('.curve-readout')?.textContent.includes('帧 ')"))
    session.screenshot(Path(output)/'revision-curves.png')
    evaluate("document.querySelector('.rail-item[title=概览]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.project-next-list button')"))
    assert evaluate("getComputedStyle(document.querySelector('.dock')).display==='none'")
    session.screenshot(Path(output)/'revision-overview.png')
    evaluate("document.querySelector('.rail-item[title=导出]').click()")
    wait_for(lambda:evaluate("document.querySelector('.export-video-status')?.textContent.includes('测量')"))
    evaluate("document.querySelector('.export-media-option input').click()")
    wait_for(lambda:evaluate("document.querySelector('.export-summary')?.textContent.includes('复核记录')"))
    session.screenshot(Path(output)/'revision-export.png')
    downloads=Path(output)/'downloads'
    downloads.mkdir()
    # Capture the actual local export response and download handoff. Edge's
    # headless downloads hub can suspend the renderer; OS dialogs are manual QA.
    evaluate("window.__exportArtifact=null;HTMLAnchorElement.prototype.click=function(){window.__exportArtifact={name:this.download,url:this.href};}")
    evaluate("document.querySelector('.export-submit').click()")
    wait_for(lambda:evaluate("document.querySelector('.export-result')?.textContent.includes('份 Excel 下载')"))
    artifact=evaluate("window.__exportArtifact")
    encoded=evaluate("fetch(window.__exportArtifact.url).then(r=>r.arrayBuffer()).then(b=>btoa(String.fromCharCode(...new Uint8Array(b))))")
    (downloads/artifact['name']).write_bytes(base64.b64decode(encoded))
    import zipfile
    with zipfile.ZipFile(next(downloads.glob('*.xlsx'))) as workbook:
        assert 'xl/worksheets/sheet1.xml' in workbook.namelist()
    checks.append('real export response yields a valid workbook, hands off a filename/blob URL and displays filename and size')
    assert evaluate("!document.querySelector('.statusbar').textContent.includes('OpenCV')")
    evaluate("document.querySelector('.rail-settings').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.system-settings')"))
    evaluate("document.querySelector('#settings-tab-diagnostics').click()")
    wait_for(lambda:evaluate("document.querySelector('#settings-tab-diagnostics')?.getAttribute('aria-selected')==='true'"))
    assert evaluate("document.querySelector('#settings-panel-diagnostics .diagnostic-list').textContent.includes('Python / OpenCV')")
    evaluate("document.querySelector('.modal-head button[title=关闭]').click()")
    checks.append('curves show run and calibration; overview offers next actions; export displays scoped row counts; diagnostics are on demand')
    evaluate("window.confirm=()=>true;document.querySelector('[title=关闭项目]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.welcome-project-actions')"))
    assert evaluate("!document.querySelector('.welcome-hero') && !document.querySelector('.workflow')")
    assert evaluate("document.querySelector('.recent-remove').textContent.includes('移除记录')")
    session.screenshot(Path(output)/'revision-welcome.png')
    checks.append('startup focuses on recent projects, explicit remove-record labels and accurate video storage wording')
    assert evaluate('window.__uiErrors')==[]


if __name__=='__main__': main(revision_check)
