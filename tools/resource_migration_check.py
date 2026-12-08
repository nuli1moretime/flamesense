"""实际重建 CPU 环境后验证资源迁移；只针对指定的隔离验收目录。"""
import argparse,json,os,sys,time
from pathlib import Path


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True);parser.add_argument('--target',type=Path,required=True)
    args=parser.parse_args();source=args.source.resolve();target=args.target.resolve()
    if not (source/'resources/.flamesense-resources').is_file():raise ValueError('需要隔离安装验收目录')
    os.environ.update(FLAMESENSE_HOME=str(source/'home'),FLAMESENSE_RUNTIME_DIR=str(source/'runtime'),
        FLAMESENSE_FLAMESEG_DIR=str(source/'no-external-models'),FLAMESENSE_INFERENCE_DEVICE='cpu')
    os.environ.pop('FLAMESENSE_RESOURCE_DIR',None)
    app=Path(__file__).resolve().parents[1];sys.path[:0]=[str(app/'vendor/python'),str(app/'backend')]
    from app import resource_paths as paths,resource_service as service,model_deployment as deploy
    paths.atomic_json(paths.SETTINGS,{'root':str(source/'resources'),'device':'cpu','setup_seen':True})
    original=paths.managed_model('firesegunet');assert original
    service.configure(root=str(target))
    deadline=time.monotonic()+600;last=None
    while deploy.operation.locked():
        state=deploy.status()
        if state['stage']!=last:print(state['stage'],flush=True);last=state['stage']
        if time.monotonic()>deadline:deploy.stop_current();raise TimeoutError(state)
        time.sleep(.5)
    assert deploy.status()['stage']=='done',deploy.status()
    assert paths.resource_root()==target
    directory,python=paths.managed_model('firesegunet')
    assert directory.is_relative_to(target) and python.is_relative_to(target)
    actual=deploy.verify_worker('firesegunet',target,directory,python,'cpu')
    assert original[0].is_dir() and original[1].is_file()
    result=dict(migration='PASS',runtime=actual,source_preserved=True,target=str(target))
    (source/'migration-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result),flush=True)


if __name__=='__main__':main()
