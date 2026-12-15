"""运行固定权重的 FireSegUNet、SegFormer 和 YOLOv8s/TinySAM。

协议与 SAM 3 相同；这三种模型采用清单中的固定参数，不使用文本提示。
CPU 与 CUDA 共用相同的 FP32 预处理、推理及原图尺寸后处理。
"""
# 推理工作进程通过标准输入输出协议接收图像帧并返回掩膜，避免在 API 进程中加载模型。
import sys
from pathlib import Path
output=sys.stdout.buffer
sys.stdout=sys.stderr
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import os,struct,importlib.util
import numpy as np
from app.vision.local_models import PIPELINES,verify_assets,file_path
from app.vision.inference_runtime import configure_device,ensure_cpu_memory


def make_infer(algorithm,root,device):
    import torch
    import torch.nn.functional as F
    from PIL import Image
    spec=PIPELINES[algorithm];settings=spec['settings']
    verify_assets(algorithm,root)
    if algorithm=='yolov8s_tinysam':
        sys.path.insert(0,str(root/'vendor/TinySAM'))
        from tinysam import sam_model_registry,SamPredictor
        from ultralytics import YOLO
        segmenter=sam_model_registry['vit_t'](checkpoint=str(file_path(root,spec['weights'][0]))).to(device).eval()
        predictor=SamPredictor(segmenter)
        detector=YOLO(str(file_path(root,spec['weights'][1])))
        fire=[i for i,name in detector.names.items() if name.lower() in settings['fire_class_names']]
        if detector.task!='detect' or not fire:raise ValueError('Invalid fire detector labels')
        def infer(bgr):
            rgb=bgr[:,:,::-1].copy();mask=np.zeros(bgr.shape[:2],bool)
            result=detector.predict(source=bgr,imgsz=settings['detector_image_size'],conf=settings['detector_confidence'],iou=settings['nms_iou'],classes=fire,device=device,verbose=False)[0]
            if result.boxes is not None and len(result.boxes):
                predictor.set_image(rgb)
                for box in result.boxes.xyxy.detach().cpu().numpy():
                    masks,scores,_=predictor.predict(box=box)
                    mask|=masks[int(np.argmax(scores))].astype(bool)
            return mask
        return infer
    if algorithm=='firesegunet':
        source=file_path(root,'vendor/FireSegUNet/utils/model_library/unet_proposed.py')
        module_spec=importlib.util.spec_from_file_location('flamesense_pinned_firesegunet',source)
        module=importlib.util.module_from_spec(module_spec);module_spec.loader.exec_module(module)
        model=module.UNet(num_classes=1,in_channels=3,depth=5,start_filts=32)
        checkpoint=torch.load(file_path(root,spec['weights'][0]),map_location='cpu',weights_only=True)
        model.load_state_dict({key.removeprefix('model.'):value for key,value in checkpoint['state_dict'].items()},strict=True)
        model=model.to(device).eval()
        def infer(bgr):
            image=Image.fromarray(bgr[:,:,::-1]).resize(tuple(settings['input_size']),resample=Image.Resampling.BILINEAR)
            tensor=torch.from_numpy(np.array(image,dtype=np.float32)/255).permute(2,0,1).unsqueeze(0).to(device)
            logits=F.interpolate(model(tensor),size=bgr.shape[:2],mode='bilinear',align_corners=False)
            return (logits[0,0]>settings['logit_threshold']).cpu().numpy()
        return infer
    if algorithm=='segformer_b0_flame':
        from transformers import AutoImageProcessor,SegformerForSemanticSegmentation
        checkpoint=file_path(root,spec['weights'][0]).parent
        processor=AutoImageProcessor.from_pretrained(checkpoint,local_files_only=True,backend=settings['processor_backend'])
        model=SegformerForSemanticSegmentation.from_pretrained(checkpoint,local_files_only=True,use_safetensors=True).to(device).eval()
        if str(model.config.id2label[settings['fire_class_id']]).lower()!='fire':raise ValueError('Invalid segmentation labels')
        def infer(bgr):
            inputs=processor(images=Image.fromarray(bgr[:,:,::-1]),return_tensors='pt').to(device)
            logits=F.interpolate(model(**inputs).logits,size=bgr.shape[:2],mode='bilinear',align_corners=False)
            return (logits[0].argmax(0)==settings['fire_class_id']).cpu().numpy()
        return infer
    raise ValueError('Unknown model')


def exact(stream,size):
    chunks=[];remaining=size
    while remaining:
        chunk=stream.read(remaining)
        if not chunk:raise EOFError('Incomplete frame protocol')
        chunks.append(chunk);remaining-=len(chunk)
    return b''.join(chunks)


def main():
    algorithm,root=sys.argv[1],Path(sys.argv[2]).resolve()
    cache=Path(os.environ.get('FLAMESENSE_MODEL_CACHE',root/'.cache'))
    for name,key in [('ultralytics','YOLO_CONFIG_DIR'),('torch','TORCH_HOME'),('huggingface','HF_HOME'),('matplotlib','MPLCONFIGDIR')]:
        os.environ[key]=str(cache/name)
    import torch
    device=configure_device(torch)
    if device=='cpu':ensure_cpu_memory(sum(file_path(root,p).stat().st_size for p in PIPELINES[algorithm]['weights']))
    with torch.inference_mode():
        infer=make_infer(algorithm,root,device)
        output.write(f'ready {device} float32\n'.encode('ascii'));output.flush();stream=sys.stdin.buffer
        while header:=stream.read(8):
            if len(header)!=8:raise EOFError('Incomplete frame header')
            height,width=struct.unpack('<II',header)
            if height==width==0:
                if device=='cuda':torch.cuda.empty_cache()
                continue
            if not 0<height<=20000 or not 0<width<=20000:raise ValueError('Invalid frame dimensions')
            _,_,prompt_size=struct.unpack('<ddH',exact(stream,18))
            exact(stream,prompt_size)
            frame=np.frombuffer(exact(stream,height*width*3),np.uint8).reshape(height,width,3)
            if device=='cpu':ensure_cpu_memory()
            mask=infer(frame)
            if mask.shape!=(height,width):raise ValueError('Invalid original-size mask')
            output.write(mask.astype(np.uint8).tobytes());output.flush()

if __name__=='__main__':main()
