// 文件职责：读取项目对话并组织预览、确认和入队。将发送预览与问题及关联数据绑定。
import { useEffect, useState } from "react";
import { request } from "../api";
import { useLatestList } from "../hooks/useLatestList";

interface Entry {
  id: string;
  question: string;
  response: string | null;
  status: string;
  stage: string;
}
interface Preview {
  draft_id: string;
  endpoint: string;
  model: string;
  prompt: string;
}

const loadHistory = (signal: AbortSignal) => request<Entry[]>("/chat", { signal });

export function ChatPanel({ mediaIds }: { mediaIds: string[] }) {
  const { data: entries, loading, error: historyError, retry } = useLatestList("chat", loadHistory, 0, 2000);
  const [question, setQuestion] = useState("");
  const [draft, setDraft] = useState<{ preview: Preview; input: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [history, setHistory] = useState(true);
  const [approved, setApproved] = useState(false);

  // 预览包含生成时的完整输入。即使用户在请求途中更换视频，也只允许发送当前输入的预览。
  const input = JSON.stringify({ question, media_ids: mediaIds, include_history: history });
  const preview = draft?.input === input ? draft.preview : null;
  useEffect(() => { setDraft(null); setApproved(false); }, [input]);

  async function prepare() {
    if (busy || !question.trim()) return;
    setBusy(true);
    setError("");
    setDraft(null);
    setApproved(false);
    try {
      const result = await request<Preview>("/chat/preview", { method: "POST", body: input });
      setDraft({ preview: result, input });
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function send() {
    if (busy || !preview || !approved) return;
    setBusy(true);
    setError("");
    try {
      await request("/cloud/submit", {
        method: "POST",
        body: JSON.stringify({ draft_id: preview.draft_id, approved: true }),
      });
      setDraft(null);
      setQuestion("");
      setApproved(false);
      retry();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="chat-panel">
    <h2>对话</h2>
    {loading && !entries.length && <p role="status">正在读取对话…</p>}
    {historyError && <p role="alert" className="form-error">{historyError} <button onClick={retry}>重试</button></p>}
    {entries.map(entry => <article key={entry.id} className="chat-entry">
      <strong>你：{entry.question}</strong>
      <p>{entry.response ?? `${entry.status}　${entry.stage}`}</p>
    </article>)}
    <textarea aria-label="向 AI 提问" value={question} maxLength={6000} disabled={busy}
      onChange={event => { setQuestion(event.target.value); setDraft(null); }}/>
    <label><input type="checkbox" checked={history} disabled={busy}
      onChange={event => { setHistory(event.target.checked); setDraft(null); }}/>
      包含最近已完成的对话
    </label> <button disabled={busy || !question.trim()} onClick={() => void prepare()}>预览发送内容</button>
    {preview && <div className="chat-preview">
      <p>接收服务：{preview.endpoint}　{preview.model}</p>
      <textarea aria-label="发送预览" readOnly value={preview.prompt}/>
      <label><input type="checkbox" checked={approved} disabled={busy} onChange={event => setApproved(event.target.checked)}/>
        确认将以上内容发送至该服务
      </label>
      <button disabled={busy || !approved} onClick={() => void send()}>确认发送</button>
      <button disabled={busy} onClick={() => setDraft(null)}>取消</button>
    </div>}
    {error && <p className="form-error" role="alert">{error}</p>}
  </section>;
}
