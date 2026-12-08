// 文件职责：根据数值范围和容器尺寸计算曲线刻度及绘图区。此层不读取数据或改变测量结果。
/** 按屏幕像素安排易读刻度，保留原始测量采样。 */
// 按数据跨度生成便于读数的刻度。调用方根据绘图区像素尺寸决定期望的刻度密度。
export function axisTicks(min: number, max: number, count: number): number[] {
  const raw = (max - min) / Math.max(1, count);
  if (!Number.isFinite(raw) || raw <= 0) return [];
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = ([1, 2, 2.5, 5, 10].find(value => value * power >= raw) ?? 10) * power;
  const ticks: number[] = [];
  for (let i = Math.ceil(min / step); i <= Math.floor(max / step) && ticks.length < 100; i++) {
    ticks.push(Number((i * step).toPrecision(12)));
  }
  return ticks;
}

// 以容器像素计算绘图区边界，并从当前可见值确定纵轴范围。区域尺寸改变时可重新计算而保持字号和线宽。
export function chartLayout(width: number, height: number, values: number[]) {
  let min = 0, max = 0;
  for (const value of values) if (Number.isFinite(value)) {
    min = Math.min(min, value); max = Math.max(max, value);
  }
  if (min === max) max = min + 1;
  const padding = (max - min) * .05;
  min -= min < 0 ? padding : 0;
  max += padding;
  const left = 72, right = Math.max(left + 1, width - 24);
  const top = 14, bottom = Math.max(top + 1, height - 26);
  return {left, right, top, bottom, min, max,
    ticks: axisTicks(min, max, Math.max(1, Math.floor((bottom - top) / 42)))};
}

export function axisLabel(value: number): string {
  return Number(value.toPrecision(5)).toString();
}
