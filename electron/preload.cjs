// 文件职责：向桌面窗口暴露受限的系统操作接口，隔离 Node 运行能力。
// Minimal, explicit bridge. The renderer never receives Node primitives.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("flameShell", {
  isElectron: true,
  platform: process.platform,
  saveExcelExports: (options) => ipcRenderer.invoke("flame:save-excel-exports", options),
  pickFolder: (options) => ipcRenderer.invoke("flame:pick-folder", options),
  pickFiles: (options) => ipcRenderer.invoke("flame:pick-files", options),
  reveal: (target) => ipcRenderer.invoke("flame:reveal", target),
  // 包装 IPC 监听，回调只接收动作。返回清理函数，避免重新挂载组件后重复处理菜单事件。
  onAction: (handler) => {
    const listener = (_event, action) => handler(action);
    ipcRenderer.on("flame:action", listener);
    return () => ipcRenderer.removeListener("flame:action", listener);
  },
});
