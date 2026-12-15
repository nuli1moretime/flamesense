# 文件职责：通过界面验证事件检测、片段播放和复核写入。
"""Isolated real Edge acceptance for event review, extending stages two/three."""
import json
from pathlib import Path

import cv2
import numpy as np

from phase2_ui_check import main, wait_for
from phase3_ui_check import stage_three


def stage_four(api, session, output, checks):
    stage_three(api, session, output, checks)
    video=Path(output)/"event-evidence-demo.mp4"
    writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*"mp4v"),10,(320,240))
    assert writer.isOpened()
    try:
        for i in range(80):
            image=np.zeros((240,320,3),np.uint8)
            if i<25 or i>=50:
                height=40 if i<60 else 100
                cv2.rectangle(image,(145,170-height),(175,170),(0,140,255),-1)
                if 7<=i<=10:cv2.circle(image,(160,[172,175,179,185][i-7]),3,(0,140,255),-1)
            writer.write(image)
    finally:writer.release()
    media=api.post('/api/media/import',json={'paths':[str(video)]}).json()['items'][0]['media']
    media_root=f"/api/media/{media['id']}"
    api.post(media_root+'/proxy')
    wait_for(lambda:api.get(media_root+'/proxy').json()['status']=='ready',timeout=40)
    config=api.get(media_root+'/analysis/config').json()['config']
    config['sample_interval_s']=.2
    config['observe_droplets']=True
    run=api.post(media_root+'/analysis/runs',json=config).json()
    wait_for(lambda:api.get(media_root+'/analysis/runs').json()[0]['status']=='completed')
    root=media_root+f"/analysis/runs/{run['id']}/event-passes"
    session.call('Page.reload')
    evaluate=session.evaluate
    wait_for(lambda:evaluate("[...document.querySelectorAll('.media-row')].some(n=>n.textContent.includes('event-evidence-demo'))"))
    evaluate("[...document.querySelectorAll('.media-row')].find(n=>n.textContent.includes('event-evidence-demo')).click()")
    wait_for(lambda:evaluate("document.querySelector('video')?.readyState>=2"))
    evaluate("[...document.querySelectorAll('.rail-item')].find(n=>n.textContent.includes('事件')).click()")
    wait_for(lambda:evaluate("!!document.querySelector('.event-panel') && document.querySelector('[aria-label=事件分析记录]')?.value.length>0"))
    def click(label):
        text=json.dumps(label,ensure_ascii=False)
        wait_for(lambda:evaluate(f"[...document.querySelectorAll('.event-panel button')].find(n=>n.textContent==={text})?.disabled===false"))
        evaluate(f"[...document.querySelectorAll('.event-panel button')].find(n=>n.textContent==={text}).click()")
    evaluate("[...document.querySelectorAll('.review-settings label')].find(n=>n.textContent.includes('检测面积及形态突变')).querySelector('input').click()")
    click('检测候选事件')
    first=wait_for(lambda:(rows[0] if (rows:=api.get(root).json()) and rows[0]['status']=='completed' else None))
    wait_for(lambda:evaluate("document.querySelectorAll('.event-row').length>=3"))
    events=api.get(root+f"/{first['id']}/events").json()
    assert {'extinguishment','reignition','strengthening','droplet'} <= {event['ai_type'] for event in events}
    checks.append('real sampled-video event detection through UI, including descending detached droplet')
    event=next(event for event in events if event['ai_type']=='extinguishment')
    marker_selector=json.dumps(f".compact-event-marker[data-event-id='{event['id']}']")
    range_selector=json.dumps(f".event-block[data-event-id='{event['id']}']")
    evaluate("document.querySelector('.review-data-toggle').click()")
    evaluate("[...document.querySelectorAll('.dock-tab')].find(n=>n.textContent.includes('时间轴')).click()")
    wait_for(lambda:evaluate(f"!!document.querySelector({marker_selector})"))
    evaluate(f"document.querySelector({marker_selector}).click()")
    wait_for(lambda:evaluate(f"document.querySelector('.event-detail')?.dataset.eventId==='{event['id']}'"))
    start=max(0,event['start_s']-1)
    wait_for(lambda:abs(evaluate("document.querySelector('video').currentTime")-start)<.05)
    assert evaluate("[...document.querySelectorAll('.event-detail button')].find(n=>n.textContent==='确认事件').disabled===false")
    assert evaluate("!document.querySelector('.event-evidence')")
    checks.append('timeline selection opens the review and seeks one second before the event')
    evidence_root=media_root+f"/events/{event['id']}"
    evaluate("document.querySelector('.replay-event').click()")
    wait_for(lambda:evaluate("!document.querySelector('video').paused"))
    end=min(event['end_s']+1,8)
    wait_for(lambda:evaluate(f"document.querySelector('video').paused && document.querySelector('video').currentTime >= {end-.05}"))
    evaluate("document.querySelector('.review-decision-options input').click()")
    click('确认事件')
    wait_for(lambda:len(api.get(evidence_root+'/history').json())==1)
    assert api.get(evidence_root+'/history').json()[0]['after']['review_status']=='confirmed'
    checks.append('important event can be confirmed after video replay')
    click('编辑事件')
    wait_for(lambda:evaluate("[...document.querySelectorAll('.modal-foot button')].find(n=>n.textContent==='撤销最近操作')?.disabled===false"))
    evaluate("[...document.querySelectorAll('.modal-foot button')].find(n=>n.textContent==='撤销最近操作').click()")
    wait_for(lambda:len(api.get(evidence_root+'/history').json())==2)
    assert api.get(evidence_root+'/history').json()[-1]['action']=='undo'
    wait_for(lambda:evaluate(f"document.querySelector({range_selector})?.querySelector('.event-handle.end')?.disabled===false && !document.querySelector('[role=dialog]')"))
    checks.append('undo restores pending decision and appends audit history')
    # Drag the real end handle; pointer capture must save one edit and preserve raw interval.
    position=evaluate(f"""(() => {{
      const n=document.querySelector({range_selector}), h=n.querySelector('.event-handle.end');
      const r=h.getBoundingClientRect(), t=n.closest('.event-track').getBoundingClientRect();
      return {{x:r.left+r.width/2,y:r.top+r.height/2,dx:t.width/8*.3}};
    }})()""")
    (Path(output)/'drag-debug.json').write_text(json.dumps({'position':position,'hit':evaluate(f"document.elementFromPoint({position['x']},{position['y']})?.outerHTML")},ensure_ascii=False),encoding='utf-8')
    session.call('Input.dispatchMouseEvent',{'type':'mousePressed','x':position['x'],'y':position['y'],'button':'left','buttons':1,'clickCount':1})
    session.call('Input.dispatchMouseEvent',{'type':'mouseMoved','x':position['x']+position['dx'],'y':position['y'],'buttons':1})
    wait_for(lambda:evaluate(f"Number(document.querySelector({range_selector})?.dataset.duration)")>event['end_s']-event['start_s']+.15)
    session.call('Input.dispatchMouseEvent',{'type':'mouseReleased','x':position['x']+position['dx'],'y':position['y'],'button':'left','buttons':0,'clickCount':1})
    wait_for(lambda:len(api.get(evidence_root+'/history').json())==3)
    changed=next(row for row in api.get(root+f"/{first['id']}/events").json() if row['id']==event['id'])
    assert changed['end_s']>event['end_s']+.15 and changed['ai_end_s']==event['ai_end_s']
    checks.append('pointer drag persists final event range without changing AI evidence')
    # All normal candidates may be batch-confirmed; important checkboxes stay disabled.
    evaluate("document.querySelector('.review-list-options input')?.click()")
    wait_for(lambda:evaluate("document.querySelectorAll('.event-row input:not(:disabled)').length>0"))
    evaluate("document.querySelectorAll('.event-row input:not(:disabled)').forEach(n=>n.click())")
    wait_for(lambda:evaluate("[...document.querySelectorAll('.event-panel button')].some(n=>n.textContent.startsWith('批量确认')&&!n.disabled)"))
    evaluate("[...document.querySelectorAll('.event-panel button')].find(n=>n.textContent.startsWith('批量确认')).click()")
    wait_for(lambda:any(row['review_status']=='confirmed' and not row['important'] for row in api.get(root+f"/{first['id']}/events").json()))
    checks.append('normal candidate batch confirmation excludes important candidates')
    click('下一条待复核')
    selected=evaluate("document.querySelector('.event-detail').dataset.eventId")
    assert selected!=event['id']
    evaluate("[...document.querySelectorAll('.dock-tab')].find(n=>n.textContent.includes('测量曲线')).click()")
    wait_for(lambda:evaluate("document.querySelectorAll('.curve-event').length>0"))
    evaluate("document.querySelector('.curve-event').dispatchEvent(new MouseEvent('click',{bubbles:true}))")
    wait_for(lambda:evaluate("document.querySelector('.event-detail').dataset.eventId")!=selected)
    checks.append('next pending and curve event markers share player and review selection')
    check_review_splitter(session, checks)
    evaluate("document.querySelector('.event-panel .event-list').scrollTop=0")
    assert evaluate('window.__uiErrors')==[]
    session.screenshot(Path(output)/'events.png')
    checks.append('responsive event panel, visible timeline and no browser exceptions')


def check_review_splitter(session, checks):
    evaluate = session.evaluate
    desktop_width=evaluate('window.innerWidth')
    session.call('Emulation.setDeviceMetricsOverride',{'width':1050,'height':900,'deviceScaleFactor':1,'mobile':False})
    wait_for(lambda:evaluate("window.innerWidth===1050"))
    assert evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth")
    assert evaluate("getComputedStyle(document.querySelector('.event-panel')).display!=='none'")
    session.call('Emulation.setDeviceMetricsOverride',{'width':500,'height':900,'deviceScaleFactor':1,'mobile':False})
    wait_for(lambda:evaluate("window.innerWidth===500"))
    # Device emulation can update CSS and innerWidth before the desktop resize notification.
    evaluate("window.dispatchEvent(new Event('resize'))")
    assert evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth")
    assert evaluate("(() => {const a=document.querySelector('.center').getBoundingClientRect(),b=document.querySelector('.event-panel').getBoundingClientRect();return a.bottom<=b.top+1&&b.width>300;})()")
    wait_for(lambda:evaluate("document.querySelector('.inspector-splitter').getAttribute('aria-orientation')==='horizontal'"))
    before=evaluate("document.querySelector('.center').getBoundingClientRect().height")
    splitter=evaluate("""(() => {
      const n=document.querySelector('.inspector-splitter'), r=n.getBoundingClientRect();
      const x=r.left+r.width/2, y=r.top+r.height/2;
      return {x,y,width:r.width,height:r.height,value:n.getAttribute('aria-valuenow'),
              hit:document.elementFromPoint(x,y)?.className};
    })()""")
    assert splitter['width'] > 0 and 'inspector-splitter' in (splitter.get('hit') or ''), splitter
    session.call('Input.dispatchMouseEvent',{'type':'mouseMoved','x':splitter['x'],'y':splitter['y'],'buttons':0})
    session.call('Input.dispatchMouseEvent',{'type':'mousePressed','x':splitter['x'],'y':splitter['y'],'button':'left','buttons':1,'clickCount':1})
    session.call('Input.dispatchMouseEvent',{'type':'mouseMoved','x':splitter['x'],'y':splitter['y']+20,'button':'left','buttons':1})
    wait_for(lambda:evaluate("Number(document.querySelector('.inspector-splitter').getAttribute('aria-valuenow'))") > float(splitter['value']) + 15)
    session.call('Input.dispatchMouseEvent',{'type':'mouseReleased','x':splitter['x'],'y':splitter['y']+20,'button':'left','buttons':0,'clickCount':1})
    wait_for(lambda:evaluate("document.querySelector('.center').getBoundingClientRect().height")>before+15)
    checks.append('stacked narrow preview and review areas retain draggable height allocation')
    session.call('Emulation.clearDeviceMetricsOverride')
    wait_for(lambda:evaluate('window.innerWidth')==desktop_width)


if __name__=='__main__':main(stage_four)
