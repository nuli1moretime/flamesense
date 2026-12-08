# 文件职责：在禁用原生弹窗的隔离项目中验证创建与打开时的目录选择。
"""Exercise opening projects without any Windows native dialog dependency."""
from phase2_ui_check import main, wait_for


def check(api, session, output, checks):
    project_path = str(output / "project")
    assert api.post('/api/project/close').status_code == 200
    session.call('Page.reload')
    evaluate = session.evaluate
    wait_for(lambda: evaluate("!!document.querySelector('.welcome')"))
    evaluate("[...document.querySelectorAll('.hero-actions button')].find(b=>b.textContent.includes('打开项目')).click()")
    evaluate("[...document.querySelectorAll('.modal button')].find(b=>b.textContent.includes('浏览')).click()")
    wait_for(lambda: evaluate("!!document.querySelector('.folder-picker')"), timeout=2)
    wait_for(lambda: evaluate("document.querySelector('.picker-files').getAttribute('aria-busy')==='false'"))
    assert evaluate("document.querySelectorAll('.picker-locations button').length>0")
    checks.append('project browse opens immediately with native dialogs disabled')

    def navigate(path):
        evaluate("document.querySelector('.picker-address input').focus();document.querySelector('.picker-address input').select()")
        session.call('Input.insertText', {'text': str(path)})
        evaluate("document.querySelector('.picker-address').requestSubmit()")
        wait_for(lambda: evaluate("document.querySelector('.picker-files').getAttribute('aria-busy')==='false'"))

    # Cancel back to the startup page and verify the same picker on creation.
    evaluate("document.querySelector('.modal-foot .ghost').click()")
    wait_for(lambda:evaluate("document.querySelector('[role=dialog]')?.getAttribute('aria-label')==='打开项目'"))
    evaluate("document.querySelector('.modal-foot .ghost').click()")
    evaluate("document.querySelector('.hero-actions .primary').click()")
    evaluate("document.querySelector('.modal .input-row button').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.folder-picker')"))
    navigate(output)
    evaluate("document.querySelector('.modal-foot .primary').click()")
    wait_for(lambda:evaluate("document.querySelector('[role=dialog]')?.getAttribute('aria-label')==='新建实验项目'"))
    assert evaluate("document.querySelector('.modal .input-row input').value") == str(output)
    checks.append('create-project location uses the same picker without native dialogs')
    evaluate("document.querySelector('.modal-foot .ghost').click()")
    evaluate("[...document.querySelectorAll('.hero-actions button')].find(b=>b.textContent.includes('打开项目')).click()")
    evaluate("document.querySelector('.modal .input-row button').click()")
    wait_for(lambda:evaluate("!!document.querySelector('.folder-picker')"))

    navigate(output / 'missing-folder')
    assert evaluate("!!document.querySelector('[role=alert]') && document.querySelector('.modal-foot .primary').disabled")
    checks.append('invalid folder reports error and prevents stale folder selection')
    navigate(output)
    evaluate("[...document.querySelectorAll('.picker-directory')].find(b=>b.querySelector('strong').textContent==='project').click()")
    wait_for(lambda: evaluate("document.querySelector('.picker-files').getAttribute('aria-busy')==='false'"))
    assert evaluate("document.querySelector('.picker-address input').value") == project_path
    evaluate("document.querySelector('.modal-foot .primary').click()")
    wait_for(lambda: evaluate("document.querySelector('[role=dialog]')?.getAttribute('aria-label')==='打开项目'"))
    assert evaluate("document.querySelector('.modal input').value") == project_path
    checks.append('folder navigation returns selected directory to open-project form')
    evaluate("[...document.querySelectorAll('.modal button')].find(b=>b.textContent.includes('浏览')).click()")
    wait_for(lambda: evaluate("!!document.querySelector('.folder-picker')"))
    evaluate("document.querySelector('.modal-foot .ghost').click()")
    assert evaluate("document.querySelector('.modal input').value") == project_path
    evaluate("document.querySelector('.modal-foot .primary').click()")
    wait_for(lambda: evaluate("!!document.querySelector('.app-shell') && !document.querySelector('.modal')"))
    assert evaluate('window.__uiErrors') == []
    checks.append('cancel preserves path; selected project opens successfully without UI errors')


if __name__ == '__main__':
    main(check)
