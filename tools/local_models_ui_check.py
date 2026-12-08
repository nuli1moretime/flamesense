"""Exercise the actual model selector in an isolated headless Edge window."""
import json
from pathlib import Path
from phase2_ui_check import main,wait_for

def models_check(api,session,output,checks):
 evaluate=session.evaluate
 evaluate("document.querySelectorAll('.toast-close').forEach(button=>button.click())")
 evaluate("document.querySelector('.rail-settings').click()")
 wait_for(lambda:evaluate("!!document.querySelector('#settings-tab-segmentation')"))
 evaluate("document.querySelector('#settings-tab-segmentation').click()")
 selector="#settings-panel-segmentation .settings-form select"
 wait_for(lambda:evaluate(f"document.querySelector({json.dumps(selector)})?.options.length===5"))
 choices=evaluate(f"[...document.querySelector({json.dumps(selector)}).options].map(o=>({{value:o.value,text:o.textContent,disabled:o.disabled}}))")
 for key in ['yolov8s_tinysam','firesegunet','segformer_b0_flame']:
  assert next(r for r in choices if r['value']==key)['disabled'] is False
 checks.append('Settings lists all three locally available models alongside OpenCV and SAM3')
 for key,label in [('yolov8s_tinysam','YOLOv8s + TinySAM'),('firesegunet','FireSegUNet (FLAME)'),('segformer_b0_flame','SegFormer-B0 (FLAME)')]:
  evaluate(f"(()=>{{const s=document.querySelector({json.dumps(selector)});s.value={json.dumps(key)};s.dispatchEvent(new Event('change',{{bubbles:true}}));}})()")
  wait_for(lambda:api.get('/api/system/segmentation').json()['algorithm']==key)
  wait_for(lambda:evaluate(f"document.querySelector({json.dumps(selector)}).value==={json.dumps(key)} && !document.querySelector({json.dumps(selector)}).disabled"))
  assert evaluate("!document.querySelector('#settings-panel-segmentation .form-error')")
  assert evaluate("!document.querySelector('#settings-panel-segmentation').textContent.includes('安装 SAM 3')")
  session.screenshot(Path(output)/f'model-settings-{key}.png')
  checks.append(f'UI selects and persists {label} through the real backend')
 evaluate("document.querySelector('.modal-head .icon-button').click()")
 evaluate("document.querySelector('.rail-item[title=分析]').click()")
 wait_for(lambda:evaluate("document.querySelector('.analysis-model')?.textContent==='SegFormer-B0 (FLAME)'"))
 assert not evaluate("document.querySelector('.analysis-advanced')?.textContent.includes('最大色相')")
 session.screenshot(Path(output)/'segformer-analysis-panel.png')
 checks.append('Analysis panel displays the selected model and hides irrelevant HSV controls')
 session.call('Page.reload')
 wait_for(lambda:evaluate("!!document.querySelector('.rail-settings')"))
 evaluate("document.querySelector('.rail-settings').click()")
 wait_for(lambda:evaluate("!!document.querySelector('#settings-tab-segmentation')"))
 evaluate("document.querySelector('#settings-tab-segmentation').click()")
 wait_for(lambda:evaluate(f"document.querySelector({json.dumps(selector)})?.value==='segformer_b0_flame'"))
 assert evaluate('window.__uiErrors')==[]
 checks.append('Model preference survives a full page reload without browser errors')

if __name__=='__main__':main(models_check)
