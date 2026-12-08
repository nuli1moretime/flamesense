# 文件职责：读取所选素材及分析范围的数据快照，生成 XLSX 或 CSV ZIP。
"""Snapshot exports. CSV files are bundled by table; XLSX cells are never formulas."""
import csv
import io
import zipfile
import json
from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field
from typing import Literal
from .deps import current_project
from ..errors import bad_request
from ..export_workbook import encode_workbook

router = APIRouter(tags=["exports"])


# 按指定分析范围返回轻量统计，供项目概览与导出表单复用。
# 该接口不解码视频。
@router.get("/exports/catalog")
def catalog(run_scope: Literal["all", "latest"] = "all", ctx=Depends(current_project)):
    """Small project overview; no sample frames or source-video decoding."""
    # Counts use the same run scope as the generated export. No video decoding.
    latest = "SELECT id FROM analysis_runs WHERE media_id=m.id ORDER BY created_at DESC,id DESC LIMIT 1"
    scope = f" AND r.id=({latest})" if run_scope == "latest" else ""
    event_scope = f" AND e.analysis_run_id=({latest})" if run_scope == "latest" else ""
    rows = ctx.db.query_all(f"""SELECT m.id AS media_id,
      (SELECT COUNT(*) FROM analysis_runs r WHERE r.media_id=m.id) AS run_count,
      (SELECT status FROM analysis_runs r WHERE r.media_id=m.id ORDER BY created_at DESC,id DESC LIMIT 1) AS latest_status,
      ({latest}) AS latest_run_id,
      (SELECT COUNT(*) FROM events e WHERE e.media_id=m.id AND e.review_status='pending'{event_scope}) AS pending_events,
      (SELECT em.pass_id FROM events e JOIN event_metadata em ON em.event_id=e.id WHERE e.media_id=m.id AND e.review_status='pending'{event_scope} ORDER BY e.created_at DESC,e.id DESC LIMIT 1) AS pending_pass_id,
      (SELECT COUNT(*) FROM events e WHERE e.media_id=m.id{event_scope}) AS event_count,
      (SELECT COUNT(*) FROM measurements v JOIN analysis_runs r ON r.id=v.analysis_run_id WHERE r.media_id=m.id{scope}) AS measurement_count,
      (SELECT COUNT(*) FROM measurement_reviews v JOIN analysis_runs r ON r.id=v.run_id WHERE r.media_id=m.id{scope}) AS measurement_review_count,
      (SELECT COUNT(*) FROM review_records v JOIN events e ON e.id=v.event_id WHERE e.media_id=m.id{event_scope}) AS event_review_count,
      (SELECT GROUP_CONCAT(DISTINCT unit) FROM measurements v JOIN analysis_runs r ON r.id=v.analysis_run_id WHERE r.media_id=m.id{scope}) AS units,
      (SELECT config_json FROM media_analysis_configs c WHERE c.media_id=m.id) AS saved_config
      FROM media_assets m""")
    for row in rows:
        config = json.loads(row.pop("saved_config") or "{}")
        row["calibrated"] = bool(config.get("calibration"))
    return rows


class ExportRequest(BaseModel):
    format: Literal["xlsx", "csv"] = "xlsx"
    media_ids: list[str] = Field(min_length=1, max_length=500)
    run_scope: Literal["all", "latest"] = "all"
    include_measurements: bool = True
    include_events: bool = True
    include_reviews: bool = True


# CSV 保持原字段供脚本读取，Excel 使用面向实验人员的中文工作簿。
def encode_tables(tables, format):
    if format == "xlsx":
        return encode_workbook(tables)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, rows in tables.items():
            stream = io.StringIO(newline="")
            writer = csv.writer(stream)
            for row in rows:
                writer.writerow([("'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value)
                                 if isinstance(value, str) else value for value in row])
            archive.writestr(name + ".csv", stream.getvalue().encode("utf-8-sig"))
    return output.getvalue()


# 在数据库读事务内读取一致快照，导出运行配置、原始及最终测量、事件和复核。
@router.post("/exports")
def export(request: ExportRequest, ctx=Depends(current_project)):
    ids=list(dict.fromkeys(request.media_ids))
    placeholders=','.join('?' for _ in ids)
    tables={}
    with ctx.db.connect() as conn:
        conn.execute("BEGIN")  # One consistent SQLite snapshot across all tables.
        if conn.execute(f"SELECT COUNT(*) FROM media_assets WHERE id IN ({placeholders})",ids).fetchone()[0] != len(ids):
            raise bad_request("所选视频已删除，请刷新后重试")
        # Excel 的时序页按分析时间分组，并让同一帧的各项测量连续排列。
        measurement_order = ("r.media_id,r.created_at DESC,r.id,m.time_s,m.frame_index,m.metric,m.source"
                             if request.format == "xlsx" else "r.media_id,r.id,m.time_s,m.metric,m.source")
        queries={
            "Experiment_Info": f"SELECT p.name AS project_name,m.* FROM media_assets m CROSS JOIN project p WHERE m.id IN ({placeholders})",
            "Measurements": f"SELECT r.media_id,m.* FROM measurements m JOIN analysis_runs r ON r.id=m.analysis_run_id WHERE r.media_id IN ({placeholders}) ORDER BY {measurement_order}",
            "Events": f"SELECT * FROM events WHERE media_id IN ({placeholders}) ORDER BY media_id,ai_start_s",
            "Analysis_Config": f"SELECT * FROM analysis_runs WHERE media_id IN ({placeholders}) ORDER BY media_id,created_at",
            "Measurement_Reviews": f"SELECT v.* FROM measurement_reviews v JOIN analysis_runs r ON r.id=v.run_id WHERE r.media_id IN ({placeholders})",
            "Event_Reviews": f"SELECT v.* FROM review_records v JOIN events e ON e.id=v.event_id WHERE e.media_id IN ({placeholders})",
        }
        if request.run_scope == "latest":
            # Scope every dependent table to the same deterministic latest run,
            # including interrupted/running runs rather than hiding their status.
            latest = "SELECT id FROM (SELECT id,ROW_NUMBER() OVER (PARTITION BY media_id ORDER BY created_at DESC,id DESC) AS rank FROM analysis_runs) WHERE rank=1"
            predicates={"Measurements":f"r.id IN ({latest})", "Events":f"analysis_run_id IN ({latest})", "Analysis_Config":f"id IN ({latest})", "Measurement_Reviews":f"r.id IN ({latest})", "Event_Reviews":f"e.analysis_run_id IN ({latest})"}
            for name,predicate in predicates.items():
                sql=queries[name]
                body,separator,order=sql.partition(" ORDER BY ")
                queries[name]=body+" AND "+predicate+(separator+order if separator else "")
        if not request.include_measurements:
            queries.pop("Measurements")
        if not request.include_events:
            queries.pop("Events")
        if not request.include_reviews:
            queries.pop("Measurement_Reviews")
            queries.pop("Event_Reviews")
        # Consume cursors before the snapshot closes, never reading source videos.
        for name,sql in queries.items():
            cursor=conn.execute(sql,ids)
            tables[name]=[[column[0] for column in cursor.description]] + [list(row) for row in cursor]
    content=encode_tables(tables,request.format)
    extension="xlsx" if request.format=="xlsx" else "zip"
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if extension=="xlsx" else "application/zip"
    return Response(content,media_type=mime,headers={"Content-Disposition":f'attachment; filename="FlameSense-export.{extension}"'})
