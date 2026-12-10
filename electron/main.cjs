// 文件职责：桌面主进程。复用或启动本地服务，管理应用窗口与系统操作。
// 桌面版与网页共用 React 工作台。发行包中的分析服务从真实资源目录启动。

const { app, BrowserWindow, dialog, ipcMain, Menu, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");

const isDev = !app.isPackaged;
const ROOT = isDev ? path.resolve(__dirname, "..") : path.join(process.resourcesPath, "flamesense");
app.setName("FlameSense");

function readStorageProfile() {
  if (isDev || process.env.FLAMESENSE_DESKTOP_DATA) return null;
  const profilePath = path.join(ROOT, "storage.json");
  if (!fs.existsSync(profilePath)) return null;
  const profile = JSON.parse(fs.readFileSync(profilePath, "utf8"));
  for (const key of ["stateRoot", "resourceRoot"]) {
    const value = profile?.[key];
    const normalized = typeof value === "string" ? path.resolve(value) : "";
    if (typeof value !== "string" || !path.isAbsolute(value) || path.dirname(normalized) === normalized) {
      throw new Error(`storage.json 的 ${key} 必须为独立目录的绝对路径。`);
    }
    profile[key] = normalized;
  }
  if (path.relative(profile.stateRoot, profile.resourceRoot) === "") {
    throw new Error("应用数据和模型资源必须使用不同的目录。");
  }
  return profile;
}

const storage = readStorageProfile();
const portableData = storage ? path.join(storage.stateRoot, "data") : null;
const portableTemp = storage ? path.join(storage.stateRoot, "tmp") : null;
// 新安装的数据统一放入本机目录；已有 Chromium 配置保留原路径以兼容升级。
const localData = path.join(process.env.LOCALAPPDATA || path.join(app.getPath("home"), "AppData", "Local"), "FlameSense");
const legacyDesktop = path.join(app.getPath("appData"), "FlameSense Desktop");
const desktopData = storage ? path.join(storage.stateRoot, "desktop")
  : process.env.FLAMESENSE_DESKTOP_DATA || (fs.existsSync(legacyDesktop) ? legacyDesktop : path.join(localData, "desktop"));
fs.mkdirSync(desktopData, { recursive: true });
app.setPath("userData", desktopData);
if (storage) {
  const logs = path.join(portableData, "logs");
  fs.mkdirSync(logs, { recursive: true });
  fs.mkdirSync(portableTemp, { recursive: true });
  app.setPath("sessionData", desktopData);
  app.setPath("temp", portableTemp);
  app.setAppLogsPath(logs);
}
const RUNTIME_DIR = isDev && !process.env.FLAMESENSE_DESKTOP_DATA ? path.join(ROOT, ".runtime") : path.join(desktopData, "runtime");
const RUNTIME_FILE = path.join(RUNTIME_DIR, "backend.json");
const BACKEND_LOG = path.join(RUNTIME_DIR, "backend.log");

let backendProcess = null;
let mainWindow = null;
let quitting = false;
let appOrigin = null;

function resolvePython() {
  if (!isDev) {
    const bundled = path.join(ROOT, "python", "python.exe");
    if (!fs.existsSync(bundled)) throw new Error("发行包缺少内置 Python 运行环境，请重新解压完整目录。");
    return bundled;
  }
  const candidates = [
    process.env.FLAMESENSE_PYTHON,
    path.join(ROOT, ".venv", "Scripts", "python.exe"),
    "python.exe",
  ].filter(Boolean);
  for (const candidate of candidates) {
    try {
      if (candidate === "python.exe" || fs.existsSync(candidate)) return candidate;
    } catch {
      /* keep looking */
    }
  }
  return "python.exe";
}

function readRuntime() {
  try {
    return JSON.parse(fs.readFileSync(RUNTIME_FILE, "utf8"));
  } catch {
    return null;
  }
}

function checkHealth(url) {
  return new Promise((resolve) => {
    const request = http.get(`${url}/api/health`, { timeout: 1500 }, (response) => {
      response.resume();
      resolve(response.statusCode === 200);
    });
    request.on("error", () => resolve(false));
    request.on("timeout", () => {
      request.destroy();
      resolve(false);
    });
  });
}

function isLocalRuntime(runtime) {
  return typeof runtime?.url === "string" && /^http:\/\/127\.0\.0\.1:\d{1,5}$/.test(runtime.url);
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// 检查已有本地服务是否健康。复用时保留其进程归属；新启动的子进程才由桌面程序负责关闭。
async function ensureBackend() {
  const existing = readRuntime();
  if (isDev && isLocalRuntime(existing) && (await checkHealth(existing.url))) {
    console.log("[electron] reusing running backend", existing.url);
    return existing;
  }

  fs.mkdirSync(RUNTIME_DIR, { recursive: true });
  try {
    fs.unlinkSync(RUNTIME_FILE);
  } catch {
    /* nothing to remove */
  }

  const python = resolvePython();
  const env = {
    ...process.env,
    PYTHONPATH: isDev ? [
      path.join(ROOT, "vendor", "python"),
      path.join(ROOT, "backend"),
      process.env.PYTHONPATH,
    ]
      .filter(Boolean)
      .join(path.delimiter) : "",
    PYTHONIOENCODING: "utf-8",
    FLAMESENSE_RUNTIME_DIR: RUNTIME_DIR,
    FLAMESENSE_SHELL: "electron",
  };
  if (process.env.FLAMESENSE_DESKTOP_DATA) env.FLAMESENSE_HOME = path.join(desktopData, "data");
  if (!isDev) {
    // 内置解释器使用 ._pth 声明的依赖路径，运行数据和日志放在可写目录。
    env.FLAMESENSE_INSTALL_DIR = path.dirname(process.resourcesPath);
    delete env.PYTHONHOME;
    delete env.FLAMESENSE_TOKEN;
    if (storage) {
      env.FLAMESENSE_HOME = portableData;
      env.FLAMESENSE_RESOURCE_DIR = storage.resourceRoot;
      env.TEMP = portableTemp;
      env.TMP = portableTemp;
    } else if (!process.env.FLAMESENSE_DESKTOP_DATA && !env.FLAMESENSE_HOME) {
      const legacyHome = path.join(app.getPath("appData"), "FlameSense");
      env.FLAMESENSE_HOME = fs.existsSync(legacyHome) ? legacyHome : path.join(localData, "data");
    }
    env.FLAMESENSE_FFMPEG = path.join(ROOT, "ffmpeg", "ffmpeg.exe");
    if (!fs.existsSync(env.FLAMESENSE_FFMPEG)) throw new Error("发行包缺少 FFmpeg，请重新解压完整目录。");
  }

  const log = fs.openSync(BACKEND_LOG, "w");
  let child;
  try {
    child = spawn(python, ["-B", "-m", "app.main", "--stop-with-stdin"], {
      cwd: path.join(ROOT, "backend"), env, windowsHide: true, stdio: ["pipe", log, log],
    });
  } finally {
    fs.closeSync(log);
  }
  backendProcess = child;
  let startupError;
  child.on("error", error => { startupError = error.message; });
  child.stdin.on("error", () => { /* 子进程可能先退出并关闭管道。 */ });
  child.once("exit", (code) => {
    startupError = `本地服务已退出（${code ?? "终止"}）`;
    if (backendProcess === child) backendProcess = null;
  });

  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    const runtime = readRuntime();
    if (startupError) throw new Error(`${startupError}。日志：${BACKEND_LOG}`);
    if (isLocalRuntime(runtime) && runtime.pid === child.pid && (await checkHealth(runtime.url))) return runtime;
    await wait(250);
  }
  throw new Error(`本地服务在 30 秒内未就绪。日志：${BACKEND_LOG}`);
}

// 关闭窗口时只停止本会话启动的进程，避免中断其他窗口正在使用的服务。
async function stopBackend() {
  const child = backendProcess;
  if (!child) return;
  // 关闭控制管道，允许后端保存检查点并退出。超时后回收本应用启动的进程。
  await new Promise(resolve => {
    const timer = setTimeout(() => { child.kill(); resolve(); }, 8000);
    child.once("exit", () => { clearTimeout(timer); resolve(); });
    child.stdin.end();
  });
}

function buildMenu() {
  const template = [
    {
      label: "文件",
      submenu: [
        {
          label: "打开项目文件夹…",
          accelerator: "CmdOrCtrl+O",
          click: () => mainWindow?.webContents.send("flame:action", "open-project"),
        },
        {
          label: "导入视频…",
          accelerator: "CmdOrCtrl+I",
          click: () => mainWindow?.webContents.send("flame:action", "import-media"),
        },
        { type: "separator" },
        { role: "quit", label: "退出" },
      ],
    },
    {
      label: "视图",
      submenu: [
        { role: "reload", label: "重新加载" },
        { role: "toggleDevTools", label: "开发者工具" },
        { type: "separator" },
        { role: "resetZoom", label: "重置缩放" },
        { role: "zoomIn", label: "放大" },
        { role: "zoomOut", label: "缩小" },
        { type: "separator" },
        { role: "togglefullscreen", label: "全屏" },
      ],
    },
    {
      label: "帮助",
      submenu: [
        {
          label: "诊断与日志",
          click: () => mainWindow?.webContents.send("flame:action", "open-diagnostics"),
        },
        {
          label: "关于 FlameSense",
          click: () =>
            dialog.showMessageBox(mainWindow, {
              type: "info",
              title: "关于 FlameSense",
              message: `FlameSense ${app.getVersion()}`,
              detail: "阻燃电缆燃烧实验视频分析",
            }),
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

// 窗口加载本地服务提供的 React 页面。通过 preload 暴露有限的系统操作，保持渲染进程隔离。
async function createWindow() {
  let runtime;
  try {
    runtime = await ensureBackend();
  } catch (error) {
    dialog.showErrorBox("无法启动本地分析服务", String(error.message || error));
    app.quit();
    return;
  }

  mainWindow = new BrowserWindow({
    width: 1680,
    height: 1020,
    minWidth: 1180,
    minHeight: 720,
    backgroundColor: "#0d1014",
    title: "FlameSense",
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });

  mainWindow.once("ready-to-show", () => mainWindow.show());
  appOrigin = new URL(runtime.url).origin;
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (new URL(url).origin !== appOrigin) event.preventDefault();
  });
  mainWindow.on("closed", () => {
    mainWindow = null;
  });

  await mainWindow.loadURL(runtime.url);
}

function requireWorkspace(event) {
  if (!mainWindow || event.sender !== mainWindow.webContents || new URL(event.senderFrame.url).origin !== appOrigin) {
    throw new Error("此操作仅可从本地工作台调用。");
  }
}

function excelFileStem(videoName) {
  let stem = Array.from(videoName.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_")
    .replace(/\.(mp4|mov|m4v|avi|mkv|wmv|webm|mpeg|mpg|mts|m2ts|flv|ts|3gp)$/i, "")
    .replace(/^[ .]+|[ .]+$/g, "")).slice(0, 90).join("").replace(/[ .]+$/g, "");
  if (/^(con|prn|aux|nul|conin\$|conout\$|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)/i.test(stem)) {
    stem = "_" + stem;
  }
  return stem || "视频";
}

ipcMain.handle("flame:save-excel-exports", async (event, options) => {
  requireWorkspace(event);
  const runtime = readRuntime();
  if (!isLocalRuntime(runtime) || runtime.url !== appOrigin || typeof runtime.token !== "string") {
    throw new Error("本地分析服务未就绪");
  }
  const { videos, run_scope, include_measurements, include_events, include_reviews } = options ?? {};
  if (!Array.isArray(videos) || videos.length < 1 || videos.length > 500 ||
      new Set(videos.map(video => video?.id)).size !== videos.length ||
      videos.some(video => typeof video?.id !== "string" || typeof video?.name !== "string" ||
        !video.id || video.name.length > 1024) ||
      !["all", "latest"].includes(run_scope) ||
      [include_measurements, include_events, include_reviews].some(value => typeof value !== "boolean")) {
    throw new Error("导出选项无效");
  }
  const choice = await dialog.showOpenDialog(mainWindow, {
    title: "选择 Excel 保存文件夹",
    properties: ["openDirectory", "createDirectory"],
  });
  if (choice.canceled || !choice.filePaths[0]) return { canceled: true };
  const folder = choice.filePaths[0];
  const files = [];
  const failures = [];
  for (const video of videos) {
    try {
      const response = await fetch(runtime.url + "/api/exports", {
        method: "POST",
        headers: { "X-Flame-Token": runtime.token, "Content-Type": "application/json" },
        body: JSON.stringify({
          format: "xlsx", media_ids: [video.id], run_scope,
          include_measurements, include_events, include_reviews,
        }),
      });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(typeof error.detail === "string" ? error.detail : "工作簿生成失败");
      }
      const content = Buffer.from(await response.arrayBuffer());
      const stem = excelFileStem(video.name);
      for (let number = 1; ; number++) {
        const file = number === 1 ? stem + ".xlsx" : stem + " (" + number + ").xlsx";
        const target = path.join(folder, file);
        let handle;
        try {
          handle = await fs.promises.open(target, "wx");
        } catch (error) {
          if (error.code === "EEXIST") continue;
          throw error;
        }
        try {
          try {
            await handle.writeFile(content);
          } finally {
            await handle.close();
          }
        } catch (error) {
          await fs.promises.unlink(target).catch(() => {});
          throw error;
        }
        files.push(file);
        break;
      }
    } catch (error) {
      failures.push({ name: video.name, message: error.message });
    }
  }
  return { folder, files, failures };
});

ipcMain.handle("flame:pick-folder", async (event, options = {}) => {
  requireWorkspace(event);
  const result = await dialog.showOpenDialog(mainWindow, {
    title: options.title || "选择文件夹",
    defaultPath: options.initial,
    properties: ["openDirectory", "createDirectory"],
  });
  return { paths: result.canceled ? [] : result.filePaths, cancelled: result.canceled };
});

ipcMain.handle("flame:pick-files", async (event, options = {}) => {
  requireWorkspace(event);
  const result = await dialog.showOpenDialog(mainWindow, {
    title: options.title || "选择视频文件",
    defaultPath: options.initial,
    properties: options.multiple === false ? ["openFile"] : ["openFile", "multiSelections"],
    filters: options.kind === "archive" ? [{ name: "ZIP 文件", extensions: ["zip"] }, { name: "所有文件", extensions: ["*"] }] : [
      { name: "视频文件", extensions: ["mp4", "mov", "m4v", "avi", "mkv", "wmv", "flv", "webm"] },
      { name: "所有文件", extensions: ["*"] },
    ],
  });
  return { paths: result.canceled ? [] : result.filePaths, cancelled: result.canceled };
});

ipcMain.handle("flame:reveal", (event, target) => {
  requireWorkspace(event);
  if (typeof target === "string" && target) shell.showItemInFolder(target);
  return { ok: true };
});

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(() => {
    buildMenu();
    createWindow();
    app.on("activate", () => {
      if (BrowserWindow.getAllWindows().length === 0) createWindow();
    });
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") app.quit();
  });

  app.on("before-quit", event => {
    if (!backendProcess || quitting) return;
    event.preventDefault();
    quitting = true;
    void stopBackend().finally(() => app.quit());
  });
}
