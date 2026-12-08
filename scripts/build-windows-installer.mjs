// 文件职责：把已组装的 Windows x64 目录编译为 NSIS 安装包，并生成精确卸载清单。
import { createHash, randomUUID } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { signWindowsArtifact } from "./sign-windows.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const { version } = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const release = path.join(root, "dist-installer");
const payload = path.resolve(process.argv[2] ?? path.join(release, `FlameSense-${version}-win-x64`));
const cache = path.join(root, ".runtime", "desktop-package", "downloads");
const compilerVersion = "3.12";
const archiveName = `nsis-${compilerVersion}.zip`;
const compilerArchive = path.join(cache, archiveName);
const compilerSha = "56581f90db321581c5381193d796fffcf2d24b2f8fed2160a6c6a3baa67f2c4f";
const compilerUrl = `https://downloads.sourceforge.net/project/nsis/NSIS%203/${compilerVersion}/${archiveName}`;

function run(file, args) {
  const result = spawnSync(file, args, { cwd: root, stdio: "inherit", windowsHide: true });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`命令失败（${result.status}）：${path.basename(file)}`);
}

function sha256(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

async function prepareCompiler() {
  fs.mkdirSync(cache, { recursive: true });
  if (!fs.existsSync(compilerArchive) || sha256(fs.readFileSync(compilerArchive)) !== compilerSha) {
    const reply = await fetch(compilerUrl, { signal: AbortSignal.timeout(120_000) });
    if (!reply.ok) throw new Error(`NSIS 下载失败（${reply.status}）`);
    const bytes = Buffer.from(await reply.arrayBuffer());
    if (sha256(bytes) !== compilerSha) throw new Error("NSIS SHA-256 校验失败。");
    fs.writeFileSync(compilerArchive, bytes);
  }
  // 编译器从普通临时目录运行，避免继承开发工作区的 Windows 低完整性标签。
  const compilerDir = fs.mkdtempSync(path.join(os.tmpdir(), "FlameSense-NSIS-"));
  run("tar.exe", ["-xf", compilerArchive, "-C", compilerDir]);
  return path.join(compilerDir, `nsis-${compilerVersion}`, "makensis.exe");
}

// 生成的 NSIS 宏只删除安装包内的精确路径。清理目录时不用递归删除。
function makeManifest(directory) {
  const files = [];
  const dirs = [];
  function walk(relative) {
    for (const entry of fs.readdirSync(path.join(directory, relative), { withFileTypes: true })) {
      const item = path.join(relative, entry.name);
      if (entry.isDirectory()) {
        walk(item);
        dirs.push(item);
      } else if (entry.isFile()) files.push(item);
      else throw new Error(`发行目录中含非普通文件：${item}`);
    }
  }
  walk("");
  const quote = name => name.replaceAll("$", "$$");
  const statements = files.map(item => `  Delete "\${DEST}\\${quote(item)}"`)
    .concat(dirs.map(item => `  RMDir "\${DEST}\\${quote(item)}"`));
  return ["!macro RemovePayload DEST", ...statements, "!macroend", ""].join("\r\n");
}

async function main() {
  if (process.platform !== "win32" || process.arch !== "x64") throw new Error("请在 Windows x64 上编译。");
  const meta = JSON.parse(fs.readFileSync(path.join(payload, "BUILD-INFO.json"), "utf8"));
  if (meta.app !== version) throw new Error("免安装目录版本与项目版本不同，请先重新构建桌面包。");
  for (const name of ["FlameSense.exe", "resources/flamesense/python/python.exe", "resources/flamesense/ffmpeg/ffmpeg.exe", "resources/flamesense/frontend/dist/app.js"]) {
    if (!fs.statSync(path.join(payload, name)).isFile()) throw new Error(`发行目录缺少文件：${name}`);
  }

  const compiler = await prepareCompiler();
  const work = fs.mkdtempSync(path.join(root, ".runtime", "desktop-package", "installer-"));
  const stage = path.join(work, "app");
  fs.cpSync(payload, stage, { recursive: true });
  fs.writeFileSync(path.join(stage, ".flamesense-package"), `${version}\n`);
  fs.copyFileSync(path.join(root, "docs", "WINDOWS_DESKTOP.md"), path.join(stage, "内测说明.md"));
  fs.copyFileSync(path.join(root, "docs", "RESOURCE_DEPLOYMENT.md"), path.join(stage, "模型安装与文件管理.md"));
  const manifestPath = path.join(work, "payload.nsh");
  fs.writeFileSync(manifestPath, "\uFEFF" + makeManifest(stage));
  fs.mkdirSync(release, { recursive: true });
  const target = path.join(release, `FlameSense-${version}-win-x64-Setup.exe`);
  const temporary = path.join(work, `${randomUUID()}.exe`);
  run(compiler, ["/V3", "/INPUTCHARSET", "UTF8", `/DAPP_VERSION=${version}`, `/DPAYLOAD_DIR=${stage}`,
    `/DPAYLOAD_MANIFEST=${manifestPath}`, `/DOUTPUT_FILE=${temporary}`, path.join(root, "scripts", "windows-installer.nsi")]);
  signWindowsArtifact(temporary);
  fs.renameSync(temporary, target);
  console.log(`安装包：${target}`);
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
