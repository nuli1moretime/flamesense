# 文件职责：验证目录分页、媒体过滤和不可访问路径的错误返回。
"""Local browsing stays read-only, paginated and independent of native dialogs."""
import pytest


def test_local_browser_lists_folders_and_videos_without_native_dialog(client,tmp_path,monkeypatch):
    import app.api.system as system
    def forbidden(*args,**kwargs):raise AssertionError("must not launch PowerShell")
    monkeypatch.setattr(system.subprocess,"run",forbidden)
    (tmp_path/"子文件夹").mkdir()
    (tmp_path/"实验.MP4").write_bytes(b"not probed here")
    (tmp_path/"notes.txt").write_text("not a video")
    result=client.get('/api/system/browse-videos',params={'path':str(tmp_path)})
    assert result.status_code==200
    data=result.json()
    assert [(entry['name'],entry['directory']) for entry in data['entries']]==[("子文件夹",True),("实验.MP4",False)]
    assert data['path']==str(tmp_path.resolve()) and data['parent']==str(tmp_path.parent)
    assert data['locations'] and not data['has_more']
    assert (tmp_path/"实验.MP4").read_bytes()==b"not probed here"


def test_pagination_and_unicode_search(client,tmp_path):
    for name in ('a.mp4','b.mp4','c.mp4','实验录像.MOV'):(tmp_path/name).touch()
    first=client.get('/api/system/browse-videos',params={'path':str(tmp_path),'limit':2}).json()
    assert [row['name'] for row in first['entries']]==['a.mp4','b.mp4'] and first['has_more']
    second=client.get('/api/system/browse-videos',params={'path':str(tmp_path),'limit':2,'offset':2}).json()
    assert len(second['entries'])==2 and not second['has_more']
    result=client.get('/api/system/browse-videos',params={'path':str(tmp_path),'query':'录像.mov'}).json()
    assert [row['name'] for row in result['entries']]==['实验录像.MOV']


def test_invalid_and_unavailable_folders(client,tmp_path,monkeypatch):
    assert client.get('/api/system/browse-videos',params={'path':str(tmp_path/'missing')}).status_code==404
    video=tmp_path/'video.mp4';video.touch()
    assert client.get('/api/system/browse-videos',params={'path':str(video)}).status_code==400
    assert client.get('/api/system/browse-videos',params={'path':'bad\x00path'}).status_code==400
    import app.file_browser as browser
    original=browser.os.scandir
    def denied(path):
        if str(path)==str(tmp_path):raise PermissionError()
        return original(path)
    monkeypatch.setattr(browser.os,'scandir',denied)
    response=client.get('/api/system/browse-videos',params={'path':str(tmp_path)})
    assert response.status_code==403 and response.json()['code']=='folder_forbidden'


@pytest.mark.parametrize('params',[{'offset':-1},{'limit':501},{'offset':10001}])
def test_browse_limits(client,params):
    assert client.get('/api/system/browse-videos',params=params).status_code==422


def test_browsing_requires_local_api_token(client):
    assert client.get('/api/system/browse-videos',headers={'X-Flame-Token':'wrong'}).status_code==401
