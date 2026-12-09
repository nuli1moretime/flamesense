"""项目备份与恢复：数据库使用 SQLite 在线备份，缓存和日志不进入备份。

原视频可选择一并打包。内置视频使用项目内的相对索引，恢复后重定位
媒体和来源快照；不更改已有测量结果。所有 ZIP 读写均使用有界缓冲。
"""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from contextlib import closing

from .config import RUNTIME_DIR, VIDEO_EXTENSIONS
from .errors import AppError
from .resource_paths import safe_child, atomic_json
from .project_store import MANIFEST_NAME, DB_NAME


def archive_project(ctx,destination,include_videos):
    directory=Path(destination).expanduser().resolve()
    if not directory.is_dir() or directory.is_relative_to(ctx.root.resolve()):
        raise AppError(422,"请选择项目之外的备份文件夹","invalid_backup_path")
    token=uuid.uuid4().hex[:12]
    target=directory/f'FlameSense-project-{token}.zip'
    pending=target.with_suffix('.zip.part')
    RUNTIME_DIR.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='project-backup-',dir=RUNTIME_DIR) as work:
        snapshot=Path(work)/DB_NAME
        with ctx.db.connect() as source,closing(sqlite3.connect(snapshot)) as dest:
            source.backup(dest)
        manifest=dict(ctx.manifest)
        manifest.pop('bundled_media',None)
        media={}
        try:
            with zipfile.ZipFile(pending,'w',zipfile.ZIP_DEFLATED,allowZip64=True) as bundle:
                bundle.write(snapshot,DB_NAME)
                for name in ('analysis','reports','media'):
                    folder=ctx.root/name
                    for base,dirs,files in os.walk(folder,followlinks=False):
                        dirs[:]=[d for d in dirs if not (Path(base)/d).is_symlink() and d!='originals']
                        for filename in files:
                            file=Path(base)/filename
                            if file.is_symlink() or not file.resolve().is_relative_to(ctx.root.resolve()):continue
                            bundle.write(file,file.relative_to(ctx.root).as_posix())
                if include_videos:
                    for row in ctx.db.query_all('SELECT id,file_path FROM media_assets'):
                        file=Path(row['file_path'])
                        if not file.is_file():raise AppError(409,"有原视频离线，无法生成含视频的备份","source_offline")
                        relative=f"media/originals/{row['id']}/{file.name}"
                        # 素材 ID 由项目数据库提供，依然通过同一目录边界校验。
                        safe_child(ctx.root,relative)
                        stat=file.stat();media[row['id']]=dict(path=relative,mtime_ns=stat.st_mtime_ns,size=stat.st_size)
                        if shutil.disk_usage(directory).free<stat.st_size+512*1024**2:raise AppError(409,'备份磁盘空间不足','backup_disk_full')
                        # 视频通常已压缩，直接存储可避免重新压缩长视频浪费 CPU。
                        bundle.write(file,relative,compress_type=zipfile.ZIP_STORED)
                if media:manifest['bundled_media']=media
                bundle.writestr(MANIFEST_NAME,json.dumps(manifest,ensure_ascii=False,indent=2))
            pending.replace(target)
        finally:pending.unlink(missing_ok=True)
    return {'path':str(target),'include_videos':include_videos,'size_bytes':target.stat().st_size}


def restore_project(archive,target):
    archive=Path(archive).expanduser().resolve()
    target=Path(target).expanduser().resolve()
    if not archive.is_file() or archive.suffix.lower()!='.zip':
        raise AppError(422,"请选择项目 ZIP 备份","invalid_project_archive")
    if target==target.parent or (target.exists() and any(target.iterdir())):
        raise AppError(422,"请选择空的项目恢复文件夹","restore_not_empty")
    target.mkdir(parents=True,exist_ok=True)
    created=[]
    try:
        with zipfile.ZipFile(archive) as bundle:
            if bundle.getinfo(MANIFEST_NAME).file_size>4*1024**2:raise ValueError('项目清单过大')
            manifest=json.loads(bundle.read(MANIFEST_NAME))
            if manifest.get('format')!='flamesense-project':raise ValueError('不是 FlameSense 项目备份')
            names=set()
            for item in bundle.infolist():
                if item.is_dir():continue
                path=safe_child(target,item.filename)
                normalized=path.relative_to(target).as_posix().casefold()
                if normalized in names or (item.external_attr>>16)&0o170000==0o120000:raise ValueError('备份包含重复或链接文件')
                names.add(normalized)
                if item.filename not in (MANIFEST_NAME,DB_NAME) and not item.filename.startswith(('analysis/','reports/','media/')):raise ValueError('备份包含未知文件')
                if shutil.disk_usage(target).free < item.file_size+512*1024**2:raise ValueError('磁盘空间不足以恢复备份')
                path.parent.mkdir(parents=True,exist_ok=True);created.append(path)
                with bundle.open(item) as source,path.open('wb') as output:shutil.copyfileobj(source,output,length=1024*1024)
        if not (target/DB_NAME).is_file():raise ValueError('备份缺少项目数据库')
        relocate_bundled_media(target,manifest)
    except Exception:
        # 目标必须为空才允许恢复，失败时只移除本次解压的文件。
        for file in created:file.unlink(missing_ok=True)
        raise
    return target


def relocate_bundled_media(root,manifest):
    """重定位打包视频及分析来源快照，使恢复后的中断分析仍能核对文件身份。"""
    entries=manifest.get('bundled_media',{})
    if not isinstance(entries,dict):raise ValueError('项目视频索引无效')
    if not entries:return
    with closing(sqlite3.connect(root/DB_NAME)) as db, db:
        mappings={}
        for media_id,info in entries.items():
            relative=info['path']
            if not relative.startswith('media/originals/') or Path(relative).suffix.lower() not in VIDEO_EXTENSIONS:raise ValueError('项目视频路径无效')
            file=safe_child(root,relative)
            if not file.is_file() or file.stat().st_size!=info['size']:raise ValueError('打包视频缺失或体积不符')
            row=db.execute('SELECT file_path FROM media_assets WHERE id=?',(media_id,)).fetchone()
            if row is None:raise ValueError('项目视频索引不匹配')
            old=row[0];new=str(file)
            os.utime(file,ns=(file.stat().st_atime_ns,int(info['mtime_ns'])))
            mappings[old]=new
            db.execute('UPDATE media_assets SET file_path=? WHERE id=?',(new,media_id))
        for media_id, source_json in db.execute('SELECT media_id,source_json FROM media_analysis_configs').fetchall():
            source = json.loads(source_json)
            path = source.get('path') if isinstance(source, dict) else None
            if path in mappings:
                source['path'] = mappings[path]
                db.execute('UPDATE media_analysis_configs SET source_json=? WHERE media_id=?',
                           (json.dumps(source, ensure_ascii=False), media_id))
        for run_id,config,directory in db.execute('SELECT id,config_json,result_dir FROM analysis_runs').fetchall():
            payload=json.loads(config)
            source=payload.get('source',{})
            if source.get('path') in mappings:
                source['path']=mappings[source['path']]
                db.execute('UPDATE analysis_runs SET config_json=? WHERE id=?',(json.dumps(payload,ensure_ascii=False),run_id))
                # 旧版数据库保存的是 Windows 分隔符，转成清单格式后再校验边界。
                file=safe_child(root,directory.replace('\\','/'))/'config.json'
                if file.is_file():atomic_json(file,payload)
        for task_id,payload in db.execute('SELECT id,payload_json FROM tasks').fetchall():
            value=json.loads(payload)
            source=value.get('source',{})
            if source.get('path') in mappings:
                source['path']=mappings[source['path']]
                db.execute('UPDATE tasks SET payload_json=? WHERE id=?',(json.dumps(value,ensure_ascii=False),task_id))
