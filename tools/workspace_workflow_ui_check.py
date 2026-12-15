# 文件职责：验证历史跳转、标注草稿、真实导出和从欢迎页重开项目。
"""Browser checks for history, geometry drafts, export and reopening a project."""

import base64
import json
import zipfile

from phase2_ui_check import main, wait_for
from phase3_ui_check import stage_three


def check_workflows(api, session, output, checks):
    stage_three(api, session, output, checks)
    evaluate = session.evaluate
    media = api.get("/api/media").raise_for_status().json()[0]
    root = f"/api/media/{media['id']}/analysis"
    newest, older = api.get(f"{root}/runs").raise_for_status().json()
    endpoint = f"{root}/runs/{older['id']}/event-passes"

    def detect():
        pass_id = api.post(endpoint, json={}).raise_for_status().json()["id"]
        wait_for(lambda: any(
            row["id"] == pass_id and row["status"] == "completed"
            for row in api.get(endpoint).raise_for_status().json()
        ))
        return pass_id

    old_pass, new_pass = detect(), detect()
    task = next(
        item for item in api.get("/api/tasks").raise_for_status().json()
        if item["task_type"] == "events" and item["run_id"] == old_pass
    )
    choose_settings = "[...document.querySelectorAll('.analysis-tabs button')].find(n=>n.textContent==='设置').click()"
    ignite = "[...document.querySelectorAll('.analysis-panel label')].find(n=>n.textContent.includes('点火时间（秒）')).querySelector('input')"
    evaluate(choose_settings)
    saved = api.get(f"{root}/config").raise_for_status().json()["config"]["ignition_time_s"]
    draft = 0.3
    assert draft != saved
    evaluate(f"{ignite}.focus();{ignite}.select()")
    session.call("Input.insertText", {"text": str(draft)})
    wait_for(lambda: evaluate(f"Number({ignite}.value)==={draft}"))
    evaluate("""(() => {
      const fetchBefore = window.fetch;
      window.__modelRefreshes = 0;
      window.fetch = async (...args) => {
        const result = await fetchBefore(...args);
        if (String(args[0]).includes('/vision/status') && result.ok) window.__modelRefreshes++;
        return result;
      };
      window.dispatchEvent(new Event('flame:resources-changed'));
    })()""")
    wait_for(lambda: evaluate("window.__modelRefreshes === 1"))
    assert evaluate(f"Number({ignite}.value)==={draft}")
    assert api.get(f"{root}/config").raise_for_status().json()["config"]["ignition_time_s"] == saved
    checks.append("refreshing model resources preserves the unsaved geometry draft")

    run_select = "document.querySelector('[aria-label=事件分析记录]')"
    pass_select = "document.querySelector('[aria-label=事件检测历史]')"

    def open_old_task():
        evaluate("document.querySelector('.rail-item[title=任务]').click()")
        button = f"""document.querySelector('[data-task-id="{task['id']}"] .task-result')"""
        wait_for(lambda: evaluate(f"!!{button}"))
        evaluate(f"{button}.click()")
        wait_for(lambda: evaluate(
            f"{run_select}?.value==={json.dumps(older['id'])} && {pass_select}?.value==={json.dumps(old_pass)}"
        ))

    open_old_task()
    evaluate(f"{pass_select}.value={json.dumps(new_pass)};{pass_select}.dispatchEvent(new Event('change',{{bubbles:true}}))")
    wait_for(lambda: evaluate(f"{pass_select}?.value==={json.dumps(new_pass)}"))
    open_old_task()
    evaluate(f"{run_select}.value={json.dumps(newest['id'])};{run_select}.dispatchEvent(new Event('change',{{bubbles:true}}))")
    wait_for(lambda: evaluate(f"{run_select}?.value==={json.dumps(newest['id'])} && !{pass_select}"))
    open_old_task()
    checks.append("reopening a historical task restores its exact run and pass after manual selection")

    evaluate("document.querySelector('.rail-item[title=分析]').click()")
    evaluate(choose_settings)
    wait_for(lambda: evaluate(f"Number({ignite}.value)==={draft}"))
    checks.append("viewing same-video history preserves the unsaved draft")

    # Capture the real workbook at the browser download handoff. Headless Edge
    # can suspend the page when it opens the downloads panel.
    evaluate("document.querySelector('.rail-item[title=导出]').click()")
    label = f"[...document.querySelectorAll('.export-media-option')].find(n=>n.textContent.startsWith({json.dumps(media['display_name'])}))"
    wait_for(lambda: evaluate(f"{label}?.textContent.includes('测量')"))
    evaluate(f"{label}.querySelector('input').click()")
    evaluate("""HTMLAnchorElement.prototype.click = function() {
      if (!this.download) return;
      window.__exportArtifact = {name:this.download, url:this.href};
    };""")
    evaluate("document.querySelector('.export-submit').click()")
    wait_for(lambda: evaluate("window.__exportArtifact?.name.endsWith('.xlsx')"))
    encoded = evaluate("""fetch(window.__exportArtifact.url).then(r => r.blob()).then(blob => new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    }))""")
    workbook = output / "workflow-reopen.xlsx"
    workbook.write_bytes(base64.b64decode(encoded))
    with zipfile.ZipFile(workbook) as archive:
        assert archive.testzip() is None and "xl/worksheets/sheet1.xml" in archive.namelist()
    checks.append("browser export produces and hands off a valid Excel workbook")

    evaluate("window.confirm=()=>true;document.querySelector('[title=关闭项目]').click()")
    wait_for(lambda: evaluate("!!document.querySelector('.recent-main') && !document.querySelector('.app-shell')"))
    evaluate("document.querySelector('.recent-main').click()")
    wait_for(lambda: evaluate("!!document.querySelector('.app-shell')"))
    open_old_task()
    assert evaluate("window.__uiErrors") == []
    checks.append("reopening from the welcome page preserves historical analysis and detection navigation")


if __name__ == "__main__":
    main(check_workflows)
