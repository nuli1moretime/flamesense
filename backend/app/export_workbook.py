"""将实验快照排成便于查阅的 Excel 工作簿，保留可追溯的明细。"""
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import groupby, islice
from pathlib import PurePosixPath
from typing import Iterable
from xml.sax.saxutils import escape, quoteattr
import io
import math
import zipfile


SHEET_NAMES = {
    "Experiment_Info": "实验素材", "Measurements": "测量明细", "Events": "事件结果",
    "Analysis_Config": "分析记录", "Measurement_Reviews": "测量修订", "Event_Reviews": "事件复核记录",
}

METRICS = {
    "flame_height": "火焰高度", "flame_width": "火焰宽度", "flame_area": "火焰面积",
    "blue_flame_width": "蓝焰宽度",
    "flame_top": "火焰顶部位置", "flame_bottom": "火焰底部位置", "flame_bottom_rate": "火焰底部移动速率",
    "flame_axial_distance": "沿轴火焰前锋位置", "flame_perpendicular_extent": "垂直轴线最大延伸",
    "flame_spread_rate": "沿轴可见前锋速率", "pyrolysis_axial_distance": "热解候选前锋位置",
    "pyrolysis_spread_rate": "热解候选前锋速率",
}

EVENT_TYPES = {
    "extinguishment": "熄灭候选", "reignition": "复燃候选", "droplet": "熔滴候选", "flame_jump": "火焰跳跃",
    "strengthening": "火焰增强", "weakening": "火焰减弱", "morphology": "形态突变",
    "flame_front": "前锋异常（历史）", "pyrolysis_front": "热解前锋候选突变",
}

STATUS = {
    "online": "在线", "missing": "离线", "error": "读取异常", "invalid": "无法读取",
    "pending": "待复核", "confirmed": "已确认", "rejected": "已驳回", "completed": "已完成",
    "running": "分析中", "cancelling": "正在取消", "cancelled": "已取消", "failed": "失败", "interrupted": "已中断",
    "pausing": "正在暂停", "paused": "已暂停",
}
SOURCES = {"ai": "算法测量", "final": "复核后结果"}
ACTIONS = {"edit": "修改", "confirm": "确认", "reject": "驳回", "undo": "撤销"}
VALUE_LABELS = {
    "metric": METRICS, "source": SOURCES, "review_status": STATUS, "status": STATUS,
    "ai_type": EVENT_TYPES, "final_type": EVENT_TYPES, "action": ACTIONS,
}
REVIEW_STATUS_STYLES = {"待复核": 14, "已确认": 15, "已驳回": 16}

HEADERS = {
    "project_name": "实验项目", "display_name": "素材名称", "file_name": "文件名", "file_path": "原视频路径",
    "size_bytes": "文件大小（字节）", "mtime_ns": "文件修改时间戳（纳秒）", "duration_s": "视频时长（秒）",
    "fps": "帧率（帧/秒）", "width": "画面宽度（像素）", "height": "画面高度（像素）", "frame_count": "视频总帧数",
    "codec": "视频编码", "container": "封装格式", "status": "状态", "probe_error": "读取异常说明",
    "group_id": "实验组编号", "condition_id": "工况编号", "imported_at": "导入时间（UTC）", "updated_at": "更新时间（UTC）",
    "analysis_run_id": "分析编号", "run_id": "分析编号", "media_id": "素材编号", "event_id": "事件编号",
    "metric": "测量指标", "time_s": "视频时间（秒）", "frame_index": "原视频帧号", "value": "测量值",
    "unit": "单位", "source": "数据来源", "created_at": "记录时间（UTC）", "algo_version": "算法版本",
    "config_json": "完整分析配置", "result_dir": "结果目录", "started_at": "分析开始（UTC）", "finished_at": "分析结束（UTC）",
    "progress": "分析进度", "processed_frames": "已处理采样帧数", "error_message": "错误信息",
    "ai_type": "检测类型", "ai_start_s": "检测起点（秒）", "ai_end_s": "检测终点（秒）", "ai_confidence": "检测置信度",
    "ai_description": "检测依据", "evidence_json": "原帧索引及来源", "review_status": "复核状态",
    "final_type": "复核类型", "final_start_s": "复核起点（秒）", "final_end_s": "复核终点（秒）",
    "note": "复核备注", "action": "复核操作", "before_json": "修改前记录", "after_json": "修改后记录",
    "analysis_created_at": "分析时间（UTC）", "length_unit": "长度单位", "area_unit": "面积单位", "rate_unit": "速率单位",
    **METRICS,
}

PRIMARY_COLUMNS = {
    "Experiment_Info": ("display_name", "project_name", "file_name", "duration_s", "fps", "width", "height", "frame_count", "status"),
    "Measurements": ("display_name", "analysis_created_at", "time_s", "frame_index", "metric", "value", "unit", "source"),
    "Events": ("display_name", "review_status", "ai_type", "ai_start_s", "ai_end_s", "final_type", "final_start_s", "final_end_s", "note", "ai_description"),
    "Analysis_Config": ("display_name", "status", "created_at", "processed_frames", "started_at", "finished_at", "algo_version"),
    "Measurement_Reviews": ("frame_index", "created_at", "note"),
    "Event_Reviews": ("action", "created_at", "note"),
}
ID_NAMES = dict(zip(SHEET_NAMES, ("素材编号", "测量编号", "事件编号", "分析编号", "修订编号", "复核记录编号")))
TIMELINE_METRICS = ("flame_height", "flame_width", "flame_area", "flame_top", "flame_bottom", "flame_bottom_rate",
                    "blue_flame_width")
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
MAX_ROWS = 1_048_576


@dataclass
class Sheet:
    name: str
    columns: list[str]
    rows: Iterable[tuple]
    id_name: str = "编号"


def _lookup(tables, name, value):
    rows = tables.get(name)
    if not rows or value not in rows[0] or "id" not in rows[0]:
        return {}
    i, j = rows[0].index("id"), rows[0].index(value)
    return {row[i]: row[j] for row in islice(rows, 1, None)}


def _detail_rows(rows, columns, names, created_at):
    for values in islice(rows, 1, None):
        record = dict(zip(rows[0], values))
        if "media_id" in record:
            record["display_name"] = names.get(record["media_id"])
        if "analysis_run_id" in record:
            record["analysis_created_at"] = created_at.get(record["analysis_run_id"])
        yield tuple(record.get(key) for key in columns)


def _timeline_rows(rows, names, created_at):
    columns = {key: index for index, key in enumerate(rows[0])}
    key_columns = [columns[key] for key in ("media_id", "analysis_run_id", "time_s", "frame_index")]

    def key(row):
        return tuple(row[index] for index in key_columns)

    # 按采样帧合并指标，复核结果优先，保留明确标记为缺失的值。
    for (media_id, run_id, time_s, frame_index), group in groupby(islice(rows, 1, None), key=key):
        original, corrected = {}, {}
        for row in group:
            metric = row[columns["metric"]]
            if metric in TIMELINE_METRICS:
                target = corrected if row[columns["source"]] == "final" else original
                target[metric] = (row[columns["value"]], row[columns["unit"]])
        effective = original | corrected
        if not effective:
            continue
        length_unit = next((unit for metric, (_, unit) in effective.items() if metric not in ("flame_area", "flame_bottom_rate")), None)
        values = tuple(effective.get(metric, (None, None))[0] for metric in TIMELINE_METRICS)
        yield (names.get(media_id), created_at.get(run_id), time_s, frame_index, *values,
               length_unit, effective.get("flame_area", (None, None))[1], effective.get("flame_bottom_rate", (None, None))[1],
               "final" if corrected else "ai", run_id, media_id)


def _sheets(tables):
    names = _lookup(tables, "Experiment_Info", "display_name")
    created_at = _lookup(tables, "Analysis_Config", "created_at")
    measurements = tables.get("Measurements")
    if measurements and len(measurements) > 1:
        columns = ["display_name", "analysis_created_at", "time_s", "frame_index", *TIMELINE_METRICS,
                   "length_unit", "area_unit", "rate_unit", "source", "analysis_run_id", "media_id"]
        yield Sheet("测量时序", columns, _timeline_rows(measurements, names, created_at))
    for kind, rows in tables.items():
        keys = rows[0]
        primary = PRIMARY_COLUMNS.get(kind, ())
        columns = [key for key in primary if key in keys
                   or (key == "display_name" and "media_id" in keys)
                   or (key == "analysis_created_at" and "analysis_run_id" in keys)]
        columns.extend(key for key in keys if key not in columns)
        yield Sheet(SHEET_NAMES.get(kind, kind), columns, _detail_rows(rows, columns, names, created_at), ID_NAMES.get(kind, "编号"))


def _excel_column(index):
    letters = ""
    while index:
        index, offset = divmod(index - 1, 26)
        letters = chr(65 + offset) + letters
    return letters


def _cell_text(value):
    text = str(value)
    return escape("".join(char for char in text if char in "\t\n\r" or 32 <= ord(char) <= 0xD7FF
                          or 0xE000 <= ord(char) <= 0xFFFD or 0x10000 <= ord(char) <= 0x10FFFF)[:32767])


def _localize(key, value):
    labels = VALUE_LABELS.get(key)
    if labels and isinstance(value, str):
        return ("等待分析" if key == "status" and value == "pending" else labels.get(value, value)), 0
    if key.endswith("_at") and isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value)
            if timestamp.tzinfo is not None:
                timestamp = timestamp.astimezone(timezone.utc).replace(tzinfo=None)
            serial = (timestamp - datetime(1899, 12, 30)).total_seconds() / 86400
            if serial >= 61:
                return serial, 167
        except (ValueError, OverflowError):
            pass
    if key in ("progress", "ai_confidence"):
        return value, 168
    if isinstance(value, int):
        return (str(value), 0) if abs(value) >= 10**15 else (value, 165)
    if isinstance(value, float):
        return value, 164 if key.endswith("_s") or key == "fps" else 166
    return value, 0


def _style_xml():
    formats = {164: "0.000", 165: "#,##0", 166: "#,##0.000###", 167: "yyyy-mm-dd hh:mm:ss", 168: "0.0%"}
    codes = "".join(f'<numFmt numFmtId="{num}" formatCode={quoteattr(code)}/>' for num, code in formats.items())
    fonts = "".join(f'<font><sz val="10"/><color rgb="{color}"/><name val="Microsoft YaHei"/>{bold}</font>'
                    for color, bold in (("FF233444", ""), ("FFFFFFFF", "<b/>")))
    colors = ("FF27506A", "FFF1F6F9", "FFFFF2D5", "FFE3F2EA", "FFF5E5E7")
    fills = "".join(f'<fill><patternFill patternType="solid"><fgColor rgb="{color}"/><bgColor indexed="64"/></patternFill></fill>' for color in colors)
    styles = [(0, 0, 0), (0, 1, 2)]
    styles.extend((code, 0, fill) for code in (0, *formats) for fill in (0, 3))
    styles.extend((0, 0, fill) for fill in (4, 5, 6))
    xfs = "".join(f'<xf numFmtId="{code}" fontId="{font}" fillId="{fill}" borderId="0" xfId="0"'
                  f' applyNumberFormat="{int(code!=0)}" applyFont="1" applyFill="1" applyAlignment="1">'
                  '<alignment vertical="center"/></xf>' for code, font, fill in styles)
    return (f'<styleSheet xmlns="{NS}"><numFmts count="{len(formats)}">{codes}</numFmts><fonts count="2">{fonts}</fonts>'
            '<fills count="7"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
            f'{fills}</fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(styles)}">{xfs}</cellXfs><cellStyles count="1">'
            '<cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _width(key, label):
    if key.endswith("_json") or key in ("file_path", "ai_description", "note", "error_message", "result_dir", "probe_error"):
        return 45
    if key.endswith("_id") or key == "id":
        return 36
    if key.endswith("_at") or key in ("display_name", "file_name", "project_name"):
        return 24
    return max(13, len(label)*2+5)


def _sheet_xml(output, spec, rows):
    labels = [spec.id_name if key == "id" else HEADERS.get(key, key) for key in spec.columns]
    cols = [_excel_column(index) for index in range(1, len(labels)+1)]
    widths = "".join(f'<col min="{i}" max="{i}" width="{_width(key, label)}" customWidth="1"/>'
                     for i, (key, label) in enumerate(zip(spec.columns, labels), 1))
    output.write((f'<worksheet xmlns="{NS}"><sheetViews><sheetView showGridLines="0" workbookViewId="0">'
                  '<pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" state="frozen"/>'
                  '<selection pane="bottomRight" activeCell="B2" sqref="B2"/></sheetView></sheetViews>'
                  f'<sheetFormatPr defaultRowHeight="17"/><cols>{widths}</cols><sheetData>').encode())
    header = "".join(f'<c r="{col}1" s="1" t="inlineStr"><is><t>{_cell_text(label)}</t></is></c>' for col, label in zip(cols, labels))
    output.write(f'<row r="1" ht="25" customHeight="1">{header}</row>'.encode())
    last = 1
    for number, row in enumerate(rows, 2):
        cells = []
        for col, key, value in zip(cols, spec.columns, row):
            value, fmt = _localize(key, value)
            style = 2 + number % 2
            if fmt:
                style += (fmt - 163) * 2
            status_style = REVIEW_STATUS_STYLES.get(value) if key == "review_status" else None
            cell = f'<c r="{col}{number}" s="{status_style or style}"'
            if value is None or isinstance(value, float) and not math.isfinite(value):
                cells.append(cell + '/>')
            elif isinstance(value, bool):
                cells.append(f'{cell} t="b"><v>{int(value)}</v></c>')
            elif isinstance(value, (int, float)):
                cells.append(f'{cell}><v>{value}</v></c>')
            else:
                cells.append(f'{cell} t="inlineStr"><is><t xml:space="preserve">{_cell_text(value)}</t></is></c>')
        output.write((f'<row r="{number}">'+"".join(cells)+'</row>').encode())
        last = number
    output.write(f'</sheetData><autoFilter ref="A1:{cols[-1]}{last}"/></worksheet>'.encode())


def encode_workbook(tables):
    output = io.BytesIO()
    sheet_names = []
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for spec in _sheets(tables):
            rows = iter(spec.rows)
            first = next(rows, None)
            part = 1
            while True:
                sheet_names.append(spec.name if part==1 else f"{spec.name} {part}")
                with archive.open(f"xl/worksheets/sheet{len(sheet_names)}.xml", "w") as worksheet:
                    # 每页单独保留表头，长记录在达到 Excel 行数上限时续页。
                    chunk = () if first is None else _with_first(first, islice(rows, MAX_ROWS-2))
                    _sheet_xml(worksheet, spec, chunk)
                first = next(rows, None)
                if first is None:
                    break
                part += 1
        archive.writestr("xl/styles.xml", _style_xml())
        targets = [f"worksheets/sheet{i}.xml" for i in range(1,len(sheet_names)+1)]
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml"
        parts = [("/xl/workbook.xml", "sheet.main"), ("/xl/styles.xml", "styles")]
        parts.extend((str(PurePosixPath("/xl")/target), "worksheet") for target in targets)
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         '<Default Extension="xml" ContentType="application/xml"/>' +
                         "".join(f'<Override PartName="{name}" ContentType="{content_type}.{kind}+xml"/>' for name,kind in parts)+'</Types>')
        archive.writestr("_rels/.rels", f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        entries = "".join(f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>' for i,name in enumerate(sheet_names,1))
        archive.writestr("xl/workbook.xml", f'<workbook xmlns="{NS}" xmlns:r="{REL}"><bookViews><workbookView/></bookViews><sheets>{entries}</sheets></workbook>')
        relationships = "".join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="{target}"/>' for i,target in enumerate(targets,1))
        archive.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PACKAGE_REL}">{relationships}'
                         f'<Relationship Id="rId{len(targets)+1}" Type="{REL}/styles" Target="styles.xml"/></Relationships>')
    return output.getvalue()


def _with_first(first, remaining):
    yield first
    yield from remaining
