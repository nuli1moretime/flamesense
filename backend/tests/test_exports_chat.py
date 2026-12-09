# 文件职责：核验导出文件结构、分析范围与对话草稿的数据边界。
import csv
import io
import json
import zipfile
from xml.etree import ElementTree as ET
from app.api.exports import encode_tables
from app.state import store


def test_export_formats_preserve_numbers_and_neutralize_formulas():
    tables={"Data":[["名称","值"],["=HYPERLINK(1)",-2],["中文",None]]}
    archive=zipfile.ZipFile(io.BytesIO(encode_tables(tables,"xlsx")))
    root=ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    ns={"s":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    assert root.find('.//s:f',ns) is None
    assert root.find('.//s:v',ns).text=='-2'
    for name in archive.namelist(): ET.fromstring(archive.read(name))
    archive=zipfile.ZipFile(io.BytesIO(encode_tables(tables,"csv")))
    rows=list(csv.reader(io.StringIO(archive.read('Data.csv').decode('utf-8-sig'))))
    assert rows[1]==["'=HYPERLINK(1)",'-2']
    assert rows[2]==['中文','']


def test_export_and_chat_preview_are_local(client,project_dir,synthetic_video):
    client.post('/api/project/create',json={'name':'导出验证','path':str(project_dir)}).raise_for_status()
    media=client.post('/api/media/import',json={'paths':[str(synthetic_video)]}).json()['items'][0]['media']
    for fmt in ('xlsx','csv'):
        response=client.post('/api/exports',json={'format':fmt,'media_ids':[media['id']]})
        assert response.status_code==200,response.text
        archive=zipfile.ZipFile(io.BytesIO(response.content))
        assert len(archive.namelist())>=6
    assert client.post('/api/exports',json={'media_ids':['missing']}).status_code==400
    ctx=store.current()
    config={'endpoint':'https://example.invalid/v1/chat/completions','model':'test'}
    ctx.db.execute('INSERT INTO cloud_settings(id,config_json) VALUES(1,?)',(json.dumps(config),))
    preview=client.post('/api/chat/preview',json={'question':'总结实验','media_ids':[media['id']]}).json()
    assert '总结实验' in preview['prompt']
    assert str(synthetic_video) not in preview['prompt']
    assert ctx.db.scalar('SELECT COUNT(*) FROM tasks')==0
    assert client.get('/api/chat').json()==[]
    assert client.post('/api/cloud/submit',json={'draft_id':preview['draft_id'],'approved':False}).status_code==422


def test_latest_export_scopes_measurements_and_content(client,project_dir,synthetic_video):
    client.post('/api/project/create',json={'name':'范围验证','path':str(project_dir)}).raise_for_status()
    media=client.post('/api/media/import',json={'paths':[str(synthetic_video)]}).json()['items'][0]['media']
    ctx=store.current()
    for index in (1,2):
        ctx.db.execute("INSERT INTO analysis_runs(id,media_id,status,created_at) VALUES(?,?,?,?)",(f'run{index}',media['id'],'completed',f'2026-11-0{index}'))
        ctx.db.execute("INSERT INTO measurements(id,analysis_run_id,metric,time_s,value,unit,source,created_at) VALUES(?,?,?,?,?,?,?,?)",(f'm{index}',f'run{index}','flame_height',0,index,'mm','ai','2026-11-03'))
    response=client.post('/api/exports',json={'format':'csv','media_ids':[media['id']],'run_scope':'latest','include_events':False,'include_reviews':False})
    response.raise_for_status()
    archive=zipfile.ZipFile(io.BytesIO(response.content))
    assert set(archive.namelist())=={'Experiment_Info.csv','Analysis_Config.csv','Measurements.csv'}
    rows=list(csv.DictReader(io.StringIO(archive.read('Measurements.csv').decode('utf-8-sig'))))
    assert len(rows)==1 and rows[0]['analysis_run_id']=='run2' and rows[0]['unit']=='mm'
    rows=list(csv.DictReader(io.StringIO(archive.read('Analysis_Config.csv').decode('utf-8-sig'))))
    assert len(rows)==1 and rows[0]['id']=='run2'
    response = client.post('/api/exports', json={
        'format': 'xlsx', 'media_ids': [media['id']], 'run_scope': 'latest',
        'include_events': False, 'include_reviews': False,
    })
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as workbook:
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        definition = ET.fromstring(workbook.read("xl/workbook.xml"))
        assert [sheet.get("name") for sheet in definition.findall(".//s:sheet", ns)] == [
            "测量时序", "实验素材", "测量明细", "分析记录",
        ]
        timeline = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        assert timeline.find(".//s:pane", ns).get("topLeftCell") == "B2"
        assert timeline.find("s:autoFilter", ns).get("ref") == "A1:Q2"
        cells = {cell.get("r"): cell for cell in timeline.findall(".//s:c", ns)}
        assert cells["E1"].findtext("s:is/s:t", namespaces=ns) == "火焰高度"
        assert cells["E2"].findtext("s:v", namespaces=ns) == "2.0"
        assert float(cells["B2"].findtext("s:v", namespaces=ns)) > 46000
        assert cells["F2"].find("s:v", ns) is None
        assert cells["K1"].findtext("s:is/s:t", namespaces=ns) == "蓝焰宽度"
        assert cells["K2"].find("s:v", ns) is None
        assert cells["L2"].findtext("s:is/s:t", namespaces=ns) == "mm"
        assert cells["P2"].findtext("s:is/s:t", namespaces=ns) == "run2"
    catalog=client.get('/api/exports/catalog').json()
    assert len(catalog)==1
    assert catalog[0]['run_count']==2 and catalog[0]['latest_run_id']=='run2'
    assert catalog[0]['measurement_count']==2 and catalog[0]['units']=='mm'
    assert catalog[0]['calibrated'] is False and catalog[0]['pending_pass_id'] is None
    latest=client.get('/api/exports/catalog?run_scope=latest').json()[0]
    assert latest['measurement_count']==1 and latest['event_count']==0
    assert latest['measurement_review_count']==latest['event_review_count']==0
    assert client.get('/api/exports/catalog?run_scope=invalid').status_code==422


def test_blue_flame_width_exports_numeric_values_and_empty_samples():
    measurements = [
        ["media_id", "analysis_run_id", "time_s", "frame_index", "metric", "value", "unit", "source"],
        ["video", "run", 1.0, 10, "blue_flame_width", 11.84, "mm", "ai"],
        ["video", "run", 1.1, 11, "blue_flame_width", None, "mm", "ai"],
    ]
    with zipfile.ZipFile(io.BytesIO(encode_tables({"Measurements": measurements}, "xlsx"))) as workbook:
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        timeline = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        cells = {cell.get("r"): cell for cell in timeline.findall(".//s:c", ns)}
        assert cells["K1"].findtext("s:is/s:t", namespaces=ns) == "蓝焰宽度"
        assert cells["K2"].findtext("s:v", namespaces=ns) == "11.84"
        assert cells["K3"].find("s:v", ns) is None
