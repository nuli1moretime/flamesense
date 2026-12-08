// 文件职责：复用基于窗口鼠标事件的拖动跟踪。用于跨控件拖动播放头并及时清理监听。
import { useEffect, useRef } from "react";
import type { MouseEvent as ReactMouseEvent } from "react";

/** 复用播放器与时间轴的鼠标拖动及清理。 */
export function useMouseDrag(onMove: (clientX: number) => void, identity?: unknown) {
  // 监听函数用 ref 读取最新回调，拖动过程中仍能使用最新布局，无需重复安装窗口监听。
  const callback = useRef(onMove);
  callback.current = onMove;
  const cleanup = useRef<() => void>(() => undefined);

  useEffect(() => () => cleanup.current(), [identity]);

  return (event: ReactMouseEvent<HTMLElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    cleanup.current();
    callback.current(event.clientX);
    const move = (next: MouseEvent) => callback.current(next.clientX);
    const stop = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", stop);
      window.removeEventListener("blur", stop);
      cleanup.current = () => undefined;
    };
    cleanup.current = stop;
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", stop);
    window.addEventListener("blur", stop);
  };
}
