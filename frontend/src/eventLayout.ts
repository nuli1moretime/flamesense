// 文件职责：把时间范围内的候选映射到一条轨道上的可点击标记。
import {bounded,type TimeWindow} from "./viewGeometry";

export interface TimedEvent {id:string;start_s:number;end_s:number}
export interface EventCluster<T> {left:number; events:T[]}

/** 在当前缩放比例下合并相互遮挡的起点标记。区间长度不占用相邻标记的空间。 */
export function clusterEventMarkers<T extends TimedEvent>(events:T[],view:TimeWindow,pixels:number):EventCluster<T>[] {
  const width = Math.max(1, pixels);
  const span = Math.max(.000001, view.end - view.start);
  const clusters: EventCluster<T>[] = [];
  for (const event of events.filter(item => item.end_s >= view.start && item.start_s <= view.end)
    .sort((a,b) => a.start_s - b.start_s || a.end_s - b.end_s)) {
    const left = bounded((event.start_s-view.start)/span*width, 0, Math.max(0,width-30));
    const cluster = clusters.at(-1);
    if (cluster && left < cluster.left+34) {
      cluster.events.push(event);
    } else {
      clusters.push({left,events:[event]});
    }
  }
  return clusters;
}
