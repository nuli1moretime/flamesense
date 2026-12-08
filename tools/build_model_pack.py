"""生成包含固定模型、Python 3.11 和依赖轮子的 Windows x64 离线资源包。

标准 Python 库从指定解释器复制，排除第三方 site-packages 和缓存。
依赖通过 pip 下载独立 wheel，再由目标电脑重新创建虚拟环境；不能
把本机虚拟环境原样复制给另一台电脑。输出包逐文件记录 SHA256。
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile
from email.parser import Parser


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--algorithm",required=True)
    parser.add_argument("--python",type=Path,required=True,help="完整的 Windows x64 Python 3.11")
    parser.add_argument("--assets",type=Path,required=True,help="模型文件根目录，与固定清单的相对路径一致")
    parser.add_argument("--device",choices=("cpu","cuda"),default="cpu")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--wheel-cache",type=Path,help="复用已验证安装的 uv/archive-v0 缓存，避免再次联网")
    args=parser.parse_args()
    app=Path(__file__).resolve().parents[1]
    # 工具本身只读取代码和清单，所有生成物都在 --out 所在目录。
    catalog=json.loads((app/'backend/app/vision/deployment-models.json').read_text(encoding='utf-8'))['models']
    if args.algorithm not in catalog:raise ValueError('未知模型')
    out=args.out.resolve()
    if out.exists():raise ValueError('输出文件已存在，请选择新文件名')
    out.parent.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ);env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
    def run(command,**kwargs):
        return subprocess.run([str(x) for x in command],env=env,check=True,**kwargs)
    probe=run([args.python,'-c','import sys,json,struct; print(json.dumps([sys.base_prefix,sys.version_info[:2],struct.calcsize("P")]))'],capture_output=True,text=True)
    base,version,bits=json.loads(probe.stdout)
    if version!=[3,11] or bits!=8:raise ValueError('需要 Windows x64 Python 3.11')
    from hashlib import sha256
    def digest(p):
        h=sha256()
        with p.open('rb') as f:
            for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
        return h.hexdigest()
    with tempfile.TemporaryDirectory(prefix='model-pack-',dir=out.parent) as work:
        work=Path(work)
        (work/'tmp').mkdir()
        env.update(TMP=str(work/'tmp'),TEMP=str(work/'tmp'),PIP_CACHE_DIR=str(work/'pip-cache'))
        for entry in catalog[args.algorithm]['assets']:
            source=(args.assets/entry['path']).resolve()
            if not source.is_relative_to(args.assets.resolve()) or digest(source)!=entry['sha256']:raise ValueError('模型校验失败：'+entry['path'])
            dest=work/'assets'/entry['path'];dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,dest)
        target=work/'python';target.mkdir()
        base=Path(base)
        for pattern in ('python*.exe','python*.dll','vcruntime*.dll','python*.zip'):
            for file in base.glob(pattern):shutil.copyfile(file,target/file.name)
        for folder in ('Lib','DLLs'):
            if (base/folder).is_dir():
                shutil.copytree(base/folder,target/folder,ignore=shutil.ignore_patterns('site-packages','__pycache__','*.pyc'))
        # 确认复制的标准环境可独立启动，而不是误用本机 PYTHONPATH。
        run([target/'python.exe','-I','-c','import venv,ensurepip,ssl; print("Python ready")'])
        wheels=work/'wheelhouse';wheels.mkdir()
        flavor='cpu' if args.device=='cpu' else 'cu128'
        torch=[f'torch==2.10.0+{flavor}',f'torchvision==0.25.0+{flavor}']
        if args.wheel_cache:
            # uv 保存原始 wheel 的展开内容，可重新封装；不从已安装环境猜测文件布局。
            for folder in args.wheel_cache.iterdir():
                if not folder.is_dir():continue
                for info in folder.glob('*.dist-info'):
                    if not (info/'WHEEL').is_file() or not (info/'METADATA').is_file():continue
                    meta=Parser().parsestr((info/'METADATA').read_text(encoding='utf-8'))
                    name=meta['Name'].replace('-','_');version=meta['Version']
                    if name.lower() in ('torch','torchvision') and not version.endswith('+'+flavor):continue
                    tags=[line[5:].strip() for line in (info/'WHEEL').read_text().splitlines() if line.startswith('Tag: ')]
                    tag=next((t for t in tags if t.startswith(('cp311-','py3-','py2.py3-')) or
                        ('-abi3-' in t and t.startswith('cp3') and int(t.split('-')[0][3:])<=11)),None)
                    if not tag:continue
                    wheel=wheels/f'{name}-{version}-{tag}.whl'
                    with zipfile.ZipFile(wheel,'w',zipfile.ZIP_DEFLATED,allowZip64=True) as z:
                        for file in folder.rglob('*'):
                            if file.is_file() and not file.is_symlink():z.write(file,file.relative_to(folder).as_posix())
            if not list(wheels.glob('torch-*.whl')):raise ValueError('缓存缺少指定设备的 PyTorch wheel')
        else:
            run([args.python,'-m','pip','download','--only-binary=:all:','--dest',wheels,*torch,'--index-url','https://download.pytorch.org/whl/'+flavor])
        # 明确固定本地 CPU/CUDA 构建，防止依赖解析器额外下载另一种 PyTorch。
        lock=json.loads((app/'backend/app/vision/runtime-requirements.json').read_text(encoding='utf-8'))['packages']
        packages=[f'{name}=={version}' for name,version in lock.items()]
        if not args.wheel_cache:
            run([args.python,'-m','pip','download','--only-binary=:all:','--dest',wheels,'--find-links',wheels,*torch,*packages])
        # 在发布前离线解析全部依赖，abi3 等兼容 wheel 不能因筛选遗漏。
        run([args.python,'-m','pip','install','--dry-run','--ignore-installed','--no-index','--find-links',wheels,*torch,*packages])
        files={p.relative_to(work).as_posix():digest(p) for p in work.rglob('*') if p.is_file() and p.relative_to(work).parts[0] not in ('tmp','pip-cache')}
        (work/'manifest.json').write_text(json.dumps(dict(format='flamesense-model-pack-v1',algorithm=args.algorithm,device=args.device,files=files),ensure_ascii=False,indent=2),encoding='utf-8')
        pending=out.with_name(out.name+'.part')
        try:
            with zipfile.ZipFile(pending,'w',zipfile.ZIP_DEFLATED,allowZip64=True) as z:
                for name in [*files,'manifest.json']:z.write(work/name,name)
            pending.replace(out)
        finally:pending.unlink(missing_ok=True)
    print(f'离线资源包：{out}\nSHA256：{digest(out)}')


if __name__=='__main__':main()
