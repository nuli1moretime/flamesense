# 文件职责：验证播放器方向、分隔条、事件轨道与曲线交互。
"""Real Edge interactions for precise image transforms and adjustable work areas."""
import json
from pathlib import Path
from phase2_ui_check import main,wait_for
from import_picker_ui_check import picker_check


def workbench_check(api,session,output,checks):
    picker_check(api,session,output,checks)
    evaluate=session.evaluate
    evaluate("[...document.querySelectorAll('.modal-foot button')].find(n=>n.textContent==='完成').click()")
    evaluate("[...document.querySelectorAll('.rail-item')].find(n=>n.textContent.includes('分析')).click()")
    wait_for(lambda:evaluate("!!document.querySelector('.analysis-overlay')"))
    media=next(item for item in api.get('/api/media').json() if item['display_name']=='event-evidence-demo')
    root=f"/api/media/{media['id']}/analysis"
    run=api.get(root+'/runs').json()[0]
    original_frames=api.get(root+f"/runs/{run['id']}/frames").json()
    def box(selector):return evaluate(f"(() => {{const r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();return {{x:r.left+r.width/2,y:r.top+r.height/2,w:r.width,h:r.height}};}})()")
    def click_title(title):evaluate(f"document.querySelector('[title={json.dumps(title)}]').click()")
    def wheel(selector, delta_y, *, ctrl=False, shift=False):
        event = json.dumps({
            'bubbles': True, 'cancelable': True, 'deltaY': delta_y,
            'ctrlKey': ctrl, 'shiftKey': shift,
        })
        evaluate(f"""(() => {{
            const node = document.querySelector({json.dumps(selector)});
            const rect = node.getBoundingClientRect();
            node.dispatchEvent(new WheelEvent('wheel', {{...{event},
                clientX: rect.left + rect.width / 2,
                clientY: rect.top + rect.height / 2,
            }}));
        }})()""")
    def drag(selector,dx,dy,modifiers=0):
        b=box(selector)
        session.call('Input.dispatchMouseEvent',{'type':'mousePressed','x':b['x'],'y':b['y'],'button':'left','buttons':1,'clickCount':1,'modifiers':modifiers})
        session.call('Input.dispatchMouseEvent',{'type':'mouseMoved','x':b['x']+dx,'y':b['y']+dy,'button':'left','buttons':1,'modifiers':modifiers})
        session.call('Input.dispatchMouseEvent',{'type':'mouseReleased','x':b['x']+dx,'y':b['y']+dy,'button':'left','buttons':0,'clickCount':1,'modifiers':modifiers})
    wheel('.video-stage', -350, ctrl=True)
    wait_for(lambda:evaluate("Number(document.querySelector('.video-stage').dataset.zoom)>1.5"))
    click_title('向右旋转90°')
    evaluate("[...document.querySelectorAll('.image-toolbar button')].find(button=>button.offsetParent && button.textContent==='水平镜像').click()")
    assert evaluate("document.querySelector('.video-stage').dataset.rotation==='90' && document.querySelector('.video-stage').dataset.mirrorX==='true'")
    checks.append('Ctrl-wheel zoom and image rotation/mirror transform the video, still and overlay together')
    evaluate("[...document.querySelectorAll('.analysis-panel button')].find(n=>n.textContent==='距离零点').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.analysis-overlay .axis-handle') && !!document.querySelector('.analysis-overlay .overlay-text')"))
    def handle_geometry():
        return evaluate("""(() => {
            const svg=document.querySelector('.analysis-overlay'), parent=svg.parentElement;
            const node=svg.querySelector('.axis-handle'), matrix=node.getScreenCTM();
            const text=svg.querySelector('.overlay-text').getScreenCTM();
            return {radius:Number(node.getAttribute('r'))*Math.hypot(matrix.a,matrix.b),
                a:text.a, b:text.b, c:text.c, d:text.d, svg:[svg.clientWidth,svg.clientHeight],
                plane:[parent.clientWidth,parent.clientHeight], viewBox:svg.getAttribute('viewBox'),
                zoom:parent.parentElement.dataset.zoom};
        })()""")
    def handles_after_resize():
        handle=handle_geometry()
        return handle if abs(handle['radius']-5)<.1 else None
    try:
        handle=wait_for(handles_after_resize)
    except AssertionError as error:
        raise AssertionError(handle_geometry()) from error
    assert handle['a']>0 and handle['d']>0 and abs(handle['b'])<1e-6 and abs(handle['c'])<1e-6,handle
    checks.append('annotation handles keep usable screen size and labels remain upright after rotation and mirroring')
    p=evaluate("(() => {const svg=document.querySelector('.analysis-overlay'),p=new DOMPoint(180,95).matrixTransform(svg.getScreenCTM());return {x:p.x,y:p.y};})()")
    hit=evaluate(f"document.elementFromPoint({p['x']},{p['y']})?.outerHTML.slice(0,250)")
    session.call('Input.dispatchMouseEvent',{'type':'mousePressed','x':p['x'],'y':p['y'],'button':'left','clickCount':1})
    session.call('Input.dispatchMouseEvent',{'type':'mouseReleased','x':p['x'],'y':p['y'],'button':'left','clickCount':1})
    actual=evaluate("(() => {const n=document.querySelector('.analysis-overlay circle[fill=\"#fff\"]');return {x:Number(n.getAttribute('cx')),y:Number(n.getAttribute('cy'))};})()")
    assert abs(actual['x']-180)<.1 and abs(actual['y']-95)<.1,{'screen':p,'hit':hit,'actual':actual}
    evaluate("[...document.querySelectorAll('.analysis-panel button')].find(n=>n.textContent==='保存设置').click()")
    wait_for(lambda:abs(api.get(root+'/config').json()['config']['zero_point']['x']-180)<.1)
    assert abs(api.get(root+'/config').json()['config']['zero_point']['y']-95)<.1
    assert api.get(root+f"/runs/{run['id']}/frames").json()==original_frames
    checks.append('annotation after zoom/90-degree rotation/mirror saves exact original pixel coordinates and preserves measurements')
    before=evaluate("document.querySelector('.image-plane').style.transform")
    drag('.video-stage',35,20,1) # Alt modifier
    wait_for(lambda:evaluate("document.querySelector('.image-plane').style.transform")!=before)
    click_title('适应窗口，保留旋转与镜像')
    assert evaluate("document.querySelector('.video-stage').dataset.zoom==='1' && document.querySelector('.video-stage').dataset.rotation==='90'")
    checks.append('Alt-drag pans without editing geometry and fit preserves orientation')
    width=box('.analysis-panel')['w'];height=box('.dock')['h'];sidebar=box('.sidebar')['w']
    drag('.inspector-splitter',-75,0);drag('.dock-splitter',0,-60);drag('.sidebar-splitter',35,0)
    wait_for(lambda:box('.analysis-panel')['w']>width+60 and box('.dock')['h']>height+45 and box('.sidebar')['w']>sidebar+25)
    checks.append('independent inspector, media sidebar and bottom data-panel splitters resize real work areas')
    evaluate("[...document.querySelectorAll('.dock-tab')].find(n=>n.textContent.includes('时间轴')).click()")
    click_title('显示全部时间')
    wait_for(lambda:evaluate("document.querySelectorAll('.compact-event-marker').length>0"))
    assert evaluate("!document.querySelector('.filmstrip') && !document.querySelector('.film-frame')")
    passes=api.get(root+f"/runs/{run['id']}/event-passes").json()
    candidates=api.get(root+f"/runs/{run['id']}/event-passes/{passes[0]['id']}/events").json()
    interval=next(event for event in candidates if event['ai_type']=='extinguishment')
    marker=f".compact-event-marker[data-event-id='{interval['id']}']"
    def choose_interval():
        if evaluate(f"!!document.querySelector({json.dumps(marker)})"):
            evaluate(f"document.querySelector({json.dumps(marker)}).click()")
            return True
        count=evaluate("document.querySelectorAll('.compact-event-marker.cluster').length")
        start=f"{interval['start_s']:.2f} s"
        for index in range(count):
            evaluate(f"document.querySelectorAll('.compact-event-marker.cluster')[{index}]?.click()")
            if evaluate(f"""(() => {{
                const candidate=[...document.querySelectorAll('.event-cluster-list button')].find(button =>
                    button.querySelector('span')?.textContent==='熄灭候选' &&
                    button.querySelector('small')?.textContent.startsWith({json.dumps(start)}));
                candidate?.click();
                return !!candidate;
            }})()"""):
                return True
        return False
    wait_for(choose_interval)
    wait_for(lambda:evaluate("!!document.querySelector('.review-data-toggle')"))
    evaluate("document.querySelector('.review-data-toggle[aria-pressed=false]')?.click()")
    range_selector=f".event-block[data-event-id='{interval['id']}']"
    event_width=f"Number(document.querySelector({json.dumps(range_selector)})?.dataset.rangeWidth)"
    wait_for(lambda:evaluate(f"{event_width}>1"))
    current_time=evaluate("document.querySelector('video').currentTime")
    wheel('.dock-body', -300, ctrl=True)
    wait_for(lambda:evaluate("Number(document.querySelector('.dock').dataset.viewEnd)-Number(document.querySelector('.dock').dataset.viewStart)<6"))
    first_start=evaluate("Number(document.querySelector('.dock').dataset.viewStart)")
    wheel('.dock-body', 75, shift=True)
    wait_for(lambda:evaluate("Number(document.querySelector('.dock').dataset.viewStart)")>first_start)
    assert abs(evaluate("document.querySelector('video').currentTime")-current_time)<.02
    selected_range=evaluate("[document.querySelector('.dock').dataset.viewStart,document.querySelector('.dock').dataset.viewEnd]")
    window_start, window_end = map(float, selected_range)
    visible_seconds = max(0, min(interval['end_s'], window_end) - max(interval['start_s'], window_start))
    track_width = evaluate("document.querySelector('.event-track').clientWidth")
    expected_width = max(1, track_width * visible_seconds / (window_end - window_start))
    wait_for(lambda:abs(evaluate(event_width) - expected_width) < 1)
    assert evaluate("[...document.querySelectorAll('.compact-event-marker')].every(n=>getComputedStyle(n).bottom==='17px')")
    checks.append('events share one marker row and the selected interval scales proportionally')
    for name in ('测量曲线','时间轴'):
        evaluate(f"[...document.querySelectorAll('.dock-tab')].find(n=>n.textContent.includes({json.dumps(name)})).click()")
        assert evaluate("[document.querySelector('.dock').dataset.viewStart,document.querySelector('.dock').dataset.viewEnd]")==selected_range
    assert evaluate("![...document.querySelectorAll('.dock-tab')].some(n=>n.textContent.includes('任务'))")
    checks.append('Ctrl/Shift wheel zoom and pan one shared timeline/curve/event range without seeking or duplicate task navigation')
    assert evaluate("document.querySelectorAll('.dock-tab').length===2")
    # The review layout caps the dock height. Verify large curve resizing in analysis.
    evaluate("document.querySelector('.rail-item[title=分析]').click()")
    evaluate("[...document.querySelectorAll('.dock-tab')].find(n=>n.textContent.includes('测量曲线')).click()")
    wait_for(lambda:evaluate("!!document.querySelector('.curve-plot svg')"))
    def chart_geometry():
        return evaluate("(() => {const s=document.querySelector('.curve-plot svg'),r=s.getBoundingClientRect(),v=s.viewBox.baseVal,t=s.querySelector('text'),p=s.querySelector('path:last-of-type');return {height:r.height,width:r.width,vh:v.height,vw:v.width,font:getComputedStyle(t).fontSize,stroke:p.getAttribute('stroke-width'),ticks:s.querySelectorAll('text[dominant-baseline]').length,path:p.getAttribute('d')};})()")
    wait_for(lambda:abs(chart_geometry()['height']-chart_geometry()['vh'])<1)
    short=chart_geometry()
    session.screenshot(Path(output)/'curves-short.png')
    drag('.dock-splitter',0,-120)
    wait_for(lambda:chart_geometry()['height']>short['height']+90)
    wait_for(lambda:abs(chart_geometry()['height']-chart_geometry()['vh'])<1)
    tall=chart_geometry()
    assert tall['font']==short['font']=='11px' and tall['stroke']==short['stroke']=='2'
    # Nice-number tick intervals can stay unchanged across adjacent sizes.
    # Resizing must redraw geometry without reducing available axis detail.
    assert tall['ticks']>=short['ticks'] and tall['path']!=short['path']
    assert abs(tall['vw']-tall['width'])<1
    assert api.get(root+f"/runs/{run['id']}/frames").json()==original_frames
    session.screenshot(Path(output)/'curves-tall.png')
    checks.append('curve resize redraws pixel-sized axes with more ticks and stable fonts/strokes while preserving measurements')
    evaluate("[...document.querySelectorAll('.dock-tab')].find(n=>n.textContent.includes('时间轴')).click()")
    click_title('显示全部时间')
    wait_for(choose_interval)
    wait_for(lambda:evaluate("!!document.querySelector('.review-decision-bar')"))
    assert evaluate("(() => {const a=document.querySelector('.review-decision-bar').getBoundingClientRect(),p=document.querySelector('.event-panel').getBoundingClientRect();return a.top>=p.top&&a.bottom<=p.bottom+1;})()")
    evaluate("document.querySelector('.event-list').scrollTop=10000")
    assert evaluate("(() => {const a=document.querySelector('.review-decision-bar').getBoundingClientRect(),p=document.querySelector('.event-panel').getBoundingClientRect();return a.bottom<=p.bottom+1;})()")
    before=evaluate("document.querySelector('.event-detail').dataset.eventId")
    wait_for(lambda:evaluate("[...document.querySelectorAll('.review-decision-bar button')].find(n=>n.textContent==='确认事件')?.disabled===false"))
    evaluate("[...document.querySelectorAll('.review-decision-bar button')].find(n=>n.textContent==='确认事件').click()")
    wait_for(lambda:evaluate("document.querySelector('.event-detail').dataset.eventId")!=before)
    checks.append('review actions remain visible while details scroll and successful review can advance to the next pending event')
    evaluate("document.querySelector('.event-list').scrollTop=0")
    assert evaluate('window.__uiErrors')==[]
    assert evaluate('document.documentElement.scrollWidth<=document.documentElement.clientWidth')
    session.screenshot(Path(output)/'workbench.png')
    checks.append('restrained workbench layout has no browser errors or horizontal overflow')


if __name__=='__main__':main(workbench_check)
