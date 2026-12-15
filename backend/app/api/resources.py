"""资源管理 API。无需打开项目，首次安装时即可配置模型、硬件和离线资源。"""
# 资源接口与项目生命周期解耦，使首次安装和模型修复不依赖已打开的项目。
from typing import Literal
from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field
from .. import resource_service as service, model_deployment as deployment

router = APIRouter(prefix="/system/resources",tags=["resources"])

class Configure(BaseModel):
    root: str | None = Field(default=None,max_length=32767)
    device: Literal["auto","cpu","cuda"] | None = None
    setup_seen: bool | None = None
    setup_completed: bool | None = None

class Install(BaseModel):
    device: Literal["auto","cpu","cuda"] = "auto"

class Offline(BaseModel):
    path: str = Field(min_length=1,max_length=32767)

@router.get("")
def overview():
    return service.overview()

@router.put("")
def configure(payload: Configure):
    return service.configure(**payload.model_dump())

@router.get("/operation")
def operation():
    return deployment.status()

@router.post("/cancel")
def cancel():
    return deployment.stop_current()

@router.get("/hardware")
def hardware():
    return service.hardware()

@router.get("/usage")
def usage():
    return service.usage()

@router.post("/models/{algorithm}/install",status_code=202)
def install(algorithm: str,payload: Install):
    return deployment.begin_install(algorithm,payload.device)

@router.delete("/models/{algorithm}",status_code=202)
def remove(algorithm: str):
    return service.remove_model(algorithm)

@router.post("/models/{algorithm}/test",status_code=202)
def test(algorithm:str):
    return deployment.begin_test(algorithm)

@router.post("/offline",status_code=202)
def offline(payload: Offline):
    return deployment.begin_offline(payload.path)

@router.post("/clean-cache",status_code=202)
def clean():
    return service.clean_cache()

@router.post("/diagnostics")
def diagnostics():
    return Response(service.diagnostics(),media_type="application/zip",
                    headers={"Content-Disposition":'attachment; filename="FlameSense-diagnostics.zip"'})
