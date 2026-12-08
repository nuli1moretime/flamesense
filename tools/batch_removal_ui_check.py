# 文件职责：验证批量移除确认、失败重试及磁盘原视频保留。
"""Bulk-removal confirmation, busy rejection, cancellation and tab cleanup."""
import json
import sqlite3
from pathlib import Path
from phase2_ui_check import main,wait_for
from bulk_import_ui_check import bulk_check


def removal_check(api,session,output,checks):
    bulk_check(api,session,output,checks)
    evaluate=session.evaluate
    session.call('Emulation.setDeviceMetricsOverride',{'width':1680,'height':1000,'deviceScaleFactor':1,'mobile':False})
    assets=[m for m in api.get('/api/media').json() if m['display_name'].startswith('定向视频')]
    assert len(assets)==2
    ids={m['id'] for m in assets}
    before={m['id'] for m in api.get('/api/media').json()}
    database=Path(output)/'project'/'project.db'
    with sqlite3.connect(database) as conn:
        measurements=conn.execute('SELECT COUNT(*) FROM measurements').fetchone()[0]
    wait_for(lambda:evaluate(f"document.querySelector('.media-row[data-media-id={json.dumps(assets[0]['id'])}]')?.getBoundingClientRect().width>0"))
    evaluate(f"document.querySelector('.media-row[data-media-id={json.dumps(assets[0]['id'])}]').click()")
    wait_for(lambda:evaluate("!!document.querySelector('video')"))
    evaluate("document.querySelector('.batch-select-toggle').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.batch-media-actions')"))
    assert evaluate("[...document.querySelectorAll('.batch-media-actions button')].every(n=>n.disabled)")
    for asset in assets:evaluate(f"document.querySelector('.media-row[data-media-id={json.dumps(asset['id'])}]').closest('.media-item').querySelector('input').click()")
    def click(text,scope='.modal'):
        expression=f"[...document.querySelectorAll({json.dumps(scope+' button')})].find(n=>n.textContent.trim()==={json.dumps(text)})"
        wait_for(lambda:evaluate(expression+'?.disabled===false'))
        evaluate(expression+'.click()')
    click('批量移除','.batch-media-actions')
    wait_for(lambda:evaluate("document.querySelector('.modal')?.getAttribute('aria-label')==='批量移除素材'"))
    assert evaluate("document.querySelectorAll('.batch-removal-list li').length===2&&document.querySelector('.batch-removal-notice').textContent.includes('原视频文件会保留')")
    assert {m['id'] for m in api.get('/api/media').json()}==before
    click('取消')
    wait_for(lambda:evaluate("!document.querySelector('.modal')"))
    assert evaluate("document.querySelectorAll('.media-batch-check:checked').length===2")
    checks.append('bulk removal previews both selected videos, requires explicit confirmation and cancellation preserves the selection and all records')
    # A queued selected item must prevent removal of either selected record.
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO tasks(id,task_type,status,payload_json,created_at) VALUES('ui-busy-removal','analysis','queued',?,'2026-11-05')",(json.dumps({'media_id':assets[1]['id']}),))
    click('批量移除','.batch-media-actions');click('确认移除 2 个视频')
    wait_for(lambda:evaluate("document.querySelector('.modal [role=alert]')?.textContent.includes('任务')"))
    assert {m['id'] for m in api.get('/api/media').json()}==before
    assert evaluate("document.querySelectorAll('.media-batch-check:checked').length===2")
    with sqlite3.connect(database) as conn:conn.execute("DELETE FROM tasks WHERE id='ui-busy-removal'")
    evaluate("document.querySelectorAll('.toast-close').forEach(n=>n.click())")
    session.screenshot(Path(output)/'batch-removal-confirm.png')
    checks.append('busy selected video rejects the entire removal and leaves the confirmation and selected checkboxes available to retry')
    click('确认移除 2 个视频')
    wait_for(lambda:{m['id'] for m in api.get('/api/media').json()}==before-ids)
    wait_for(lambda:evaluate("!document.querySelector('.modal')&&document.querySelector('.batch-select-toggle')?.getAttribute('aria-pressed')==='false'"))
    assert evaluate("!!document.querySelector('.overview')&&!document.querySelector('.tab.active .tab-close')")
    assert all(Path(asset['file_path']).is_file() for asset in assets)
    with sqlite3.connect(database) as conn:assert conn.execute('SELECT COUNT(*) FROM measurements').fetchone()[0]==measurements
    session.screenshot(Path(output)/'batch-removal-result.png')
    assert evaluate('window.__uiErrors')==[]
    checks.append('successful bulk removal clears only selected records and tabs, exits selection mode, preserves source videos and retains unselected analysis data')


if __name__=='__main__':main(removal_check)
