// 文件职责：提供按归属隔离的列表读取，支持取消、防抖、刷新和连续轮询。
import { useCallback, useEffect, useState } from "react";

/**
 * 列表读取的统一生命周期，identity 必须包含视频、分析记录或检测批次 ID。
 * 同一对象刷新时保留旧数据；身份变化后立即隐藏旧结果，避免串到另一视频。
 * load 用 useCallback 固定引用，依赖中包含真正影响请求的筛选条件。
 * 清理时同时取消防抖计时器和请求；过期结果、取消产生的异常都不提交。
 * 此处只管理读取：取消请求不等于撤销服务端写入，写操作仍由领域 hook 处理。
 */
export function useLatestList<T>(identity: string | null, load: (signal: AbortSignal) => Promise<T[]>, delay = 0, pollMs?: number) {
  const [snapshot, setSnapshot] = useState<{ identity: string | null; data: T[] }>({ identity: null, data: [] });
  const [status, setStatus] = useState<{ identity: string | null; loading: boolean; error: string | null }>({ identity: null, loading: false, error: null });
  const [revision, setRevision] = useState(0);
  // 写操作成功后可就地更新当前列表。函数形式只接收同一 identity 的旧内容。
  const setData = useCallback((update: T[] | ((previous: T[]) => T[])) => setSnapshot(previous => ({
    identity,
    data: typeof update === "function" ? update(previous.identity === identity ? previous.data : []) : update,
  })), [identity]);
  const retry = useCallback(() => setRevision(value => value + 1), []);

  useEffect(() => {
    if (!identity) return;
    const controller = new AbortController();
    setStatus({ identity, loading: true, error: null });
    // 请求完成后才安排下一次轮询。慢请求不会堆积，刷新和退出会终止这一轮。
    let timer: number;
    async function read() {
      try {
        const data = await load(controller.signal);
        if (controller.signal.aborted) return;
        setSnapshot({ identity, data });
        setStatus({ identity, loading: false, error: null });
      } catch (failure) {
        if (!controller.signal.aborted) setStatus({ identity, loading: false, error: (failure as Error).message });
      } finally {
        if (pollMs && !controller.signal.aborted) timer = window.setTimeout(read, pollMs);
      }
    }
    timer = window.setTimeout(read, delay);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [identity, load, delay, revision, pollMs]);

  return {
    data: identity && snapshot.identity === identity ? snapshot.data : [],
    loading: !!identity && (status.identity !== identity || status.loading),
    error: status.identity === identity ? status.error : null,
    setData, retry,
  };
}
