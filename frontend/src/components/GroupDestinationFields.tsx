// 文件职责：提供导入和移动素材共用的实验组、工况字段，限制两级选择的归属关系。
import type { ExperimentGroup } from "../types";

export interface GroupDestination { groupId:string; conditionId:string }
// 复用分组和工况选择。切换实验组时清空工况，因为工况只能属于其原实验组。
export function GroupDestinationFields({groups,value,onChange,disabled=false,labelPrefix="素材",chooseTarget=false}:{
  groups:ExperimentGroup[];value:GroupDestination;onChange:(value:GroupDestination)=>void;disabled?:boolean;labelPrefix?:string;chooseTarget?:boolean;
}) {
  const conditions=groups.find(group=>group.id===value.groupId)?.conditions??[];
  return <div className="group-destination-fields">
    <label className="field"><span>{chooseTarget?"目标实验组":"实验组"}</span><select aria-label={`${labelPrefix}实验组`} value={value.groupId} disabled={disabled} onChange={e=>onChange({groupId:e.target.value,conditionId:""})}>
      {chooseTarget&&<option value="__choose__" disabled>选择目标实验组</option>}<option value="">未分配素材</option>{groups.map(group=><option key={group.id} value={group.id}>{group.name}</option>)}
    </select></label>
    <label className="field"><span>工况</span><select aria-label={`${labelPrefix}工况`} value={value.conditionId} disabled={disabled||!conditions.length} onChange={e=>onChange({...value,conditionId:e.target.value})}><option value="">不指定工况</option>{conditions.map(condition=><option key={condition.id} value={condition.id}>{condition.name}</option>)}</select></label>
  </div>;
}
