// 文件职责：渲染应用级短时提示。消息生命周期与内容由 App 管理。
import type { ToastMessage } from "../types";
import { AlertIcon, CheckIcon, InfoIcon, CloseIcon } from "./Icons";

const ICONS = {
  success: <CheckIcon size={15} />,
  error: <AlertIcon size={15} />,
  warning: <AlertIcon size={15} />,
  info: <InfoIcon size={15} />,
};

export function Toasts({
  toasts,
  onDismiss,
}: {
  toasts: ToastMessage[];
  onDismiss: (id: number) => void;
}) {
  return (
    <div className="toasts">
      {toasts.map((toast) => (
        <div key={toast.id} className={`toast ${toast.kind}`}>
          <span className="toast-icon">{ICONS[toast.kind]}</span>
          <div className="toast-text">
            <strong>{toast.text}</strong>
            {toast.detail && <span>{toast.detail}</span>}
          </div>
          <button className="toast-close" onClick={() => onDismiss(toast.id)} title="关闭">
            <CloseIcon size={11} />
          </button>
        </div>
      ))}
    </div>
  );
}
