// 文件职责：网页启动入口。先按级联顺序载入样式，再将 App 挂载到 HTML 的 root 节点。
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
// 保留已有样式层的级联顺序，组件细化规则在后面加载。
import "./styles.css";
import "./workspace-shell.css";
import "./overview.css";
import "./player.css";
import "./inspector.css";
import "./data-dock.css";
import "./dialogs.css";
import "./responsive.css";
import "./welcome-base.css";
import "./workbench.css";
import "./design-system.css";
import "./workflow.css";
import "./management.css";
import "./welcome.css";
import "./analysis-workspace.css";
import "./resource-settings.css";

const container = document.getElementById("root");
if (!container) throw new Error("missing #root element");

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
