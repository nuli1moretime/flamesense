// 文件职责：组装 Windows x64 内测目录。资源、依赖与本机开发环境隔离。
import { createHash, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import { signWindowsArtifact } from "./sign-windows.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const staging = path.join(root, ".runtime", "desktop-package");
const downloads = path.join(staging, "downloads");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const python = process.env.FLAMESENSE_PYTHON || "python";
const electronVersion = "45.2.3";
const pythonVersion = "3.13.13";
const electronZip = `electron-v${electronVersion}-win32-x64.zip`;
const pythonZip = `python-${pythonVersion}-embed-amd64.zip`;
const ffmpegArchive = "ffmpeg-release-essentials.7z";
const electronMirror = `https://registry.npmmirror.com/-/binary/electron/v${electronVersion}`;

// Electron 的摘要取自 npm 官方发布包。FFmpeg 使用 Gyan 发布的压缩包摘要。
const assets = [
  [electronZip, `${electronMirror}/${electronZip}`, "489cd061908e697394b004298bf5ffd345c935d10e8ca197ba819f019ab2dec0"],
  [pythonZip, `https://www.python.org/ftp/python/${pythonVersion}/${pythonZip}`, "8766a8775746235e23cf5aee5027ab1060bb981d93110577adcf3508aa0cbd55"],
  [ffmpegArchive, "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.0.2-essentials_build.7z", "4705843ccaaf54257c16ad90f3e952ece33c17df964ecf7bfdbb0f49c7171077", 35430500],
];
const wheels = {
  fastapi: "0.140.7", uvicorn: "0.51.0", pydantic: "2.13.4", numpy: "2.4.6",
  "opencv-python": "4.13.0.92", starlette: "1.3.1", anyio: "4.14.2",
  "typing-extensions": "4.15.0", "pydantic-core": "2.46.4", "annotated-types": "0.7.0",
  "typing-inspection": "0.4.2", "annotated-doc": "0.0.4", h11: "0.16.0",
  click: "8.4.2", colorama: "0.4.6", idna: "3.18",
};

async function hash(file) {
  const digest = createHash("sha256");
  for await (const chunk of fs.createReadStream(file)) digest.update(chunk);
  return digest.digest("hex");
}

// 大型归档使用有界并发的字节区间读取，拼好后仍验证完整归档的摘要。
async function downloadRanges(url, destination, size) {
  const chunkSize = 1024 * 1024;
  const ranges = Array.from({ length: Math.ceil(size / chunkSize) }, (_, i) => [i * chunkSize, Math.min(size - 1, (i + 1) * chunkSize - 1)]);
  const file = await fs.promises.open(destination, "wx");
  try {
    await file.truncate(size);
    let next = 0;
    const readers = Array.from({ length: Math.min(24, ranges.length) }, async () => {
      while (next < ranges.length) {
        const [start, end] = ranges[next++];
        const response = await fetch(url, { headers: { Range: `bytes=${start}-${end}` }, signal: AbortSignal.timeout(150_000) });
        if (response.status !== 206 || response.headers.get("content-range") !== `bytes ${start}-${end}/${size}`) {
          await response.body?.cancel();
          throw new Error(`FFmpeg 下载范围响应无效: ${start}-${end}`);
        }
        const data = Buffer.from(await response.arrayBuffer());
        if (data.length !== end - start + 1) throw new Error("FFmpeg 分片长度不匹配。");
        const { bytesWritten } = await file.write(data, 0, data.length, start);
        if (bytesWritten !== data.length) throw new Error("FFmpeg 分片写入不完整。");
      }
    });
    const results = await Promise.allSettled(readers);
    const failed = results.find(result => result.status === "rejected");
    if (failed) throw failed.reason;
  } finally {
    await file.close();
  }
}

async function download(name, url, expected, size) {
  const target = path.join(downloads, name);
  if (fs.existsSync(target) && await hash(target) === expected) return target;
  const partial = `${target}.${randomUUID()}.partial`;
  try {
    if (size) await downloadRanges(url, partial, size);
    else {
      const response = await fetch(url, { signal: AbortSignal.timeout(10 * 60_000) });
      if (!response.ok || !response.body) throw new Error(`下载失败 (${response.status}): ${url}`);
      await pipeline(Readable.fromWeb(response.body), fs.createWriteStream(partial, { flags: "wx" }));
    }
    if (await hash(partial) !== expected) throw new Error(`SHA-256 校验失败: ${name}`);
    fs.renameSync(partial, target);
    console.log(`已验证 ${name}`);
    return target;
  } finally {
    fs.rmSync(partial, { force: true });
  }
}

async function fetchWheel([name, version]) {
  const url=`https://pypi.org/pypi/${name}/${version}/json`;
  const cacheFile=path.join(downloads,`${name}-${version}.pypi.json`);
  let release;
  try{release=JSON.parse(fs.readFileSync(cacheFile,"utf8"));}catch{}
  if(release?.info?.version!==version){
    try{
      const response=await fetch(url,{signal:AbortSignal.timeout(20000)});
      if(!response.ok)throw new Error(`HTTP ${response.status}`);
      release=await response.json();
    }catch{
      // 使用同一官方地址，兼容 Node fetch 无法直连的构建电脑；wheel 仍核对 SHA256。
      const reply=spawnSync(python,["-c","import sys,urllib.request; sys.stdout.buffer.write(urllib.request.urlopen(sys.argv[1],timeout=30).read())",url],{encoding:"utf8",timeout:45000,windowsHide:true});
      if(reply.status!==0)throw new Error(`无法读取官方 wheel 元数据：${name}`);
      release=JSON.parse(reply.stdout);
    }
    if(release?.info?.version!==version)throw new Error(`wheel 版本不匹配：${name}`);
    fs.writeFileSync(cacheFile,JSON.stringify(release));
  }
  const wheel = release.urls.find(({ filename }) => /-cp313-cp313-win_amd64\.whl$/.test(filename))
    ?? release.urls.find(({ filename }) => /-cp\d+-abi3-win_amd64\.whl$/.test(filename))
    ?? release.urls.find(({ filename }) => /-(?:py2\.)?py3-none-any\.whl$/.test(filename));
  if (!wheel) throw new Error(`缺少适用于内置 Python 的 wheel: ${name}`);
  return download(wheel.filename, wheel.url, wheel.digests.sha256);
}

function run(exe, args, options = {}) {
  const result = spawnSync(exe, args, { cwd: root, stdio: "inherit", windowsHide: true, ...options });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`命令失败（${result.status}）: ${exe} ${args.join(" ")}`);
}

async function main() {
  if (process.platform !== "win32" || process.arch !== "x64") throw new Error("请在 Windows x64 上构建测试包。");
  fs.mkdirSync(downloads, { recursive: true });
  const [archives, wheelFiles] = await Promise.all([
    Promise.all(assets.map(([name, url, expected, size]) => download(name, url, expected, size))),
    Promise.all(Object.entries(wheels).map(fetchWheel)),
  ]);
  run(process.execPath, ["scripts/build.mjs"]);

  // 每次在新目录组装，失败不会覆盖已验收的旧包。
  const buildRoot = fs.mkdtempSync(path.join(staging, "build-"));
  const output = path.join(buildRoot, `FlameSense-${manifest.version}-win-x64`);
  const appDir = path.join(output, "resources", "app");
  const resources = path.join(output, "resources", "flamesense");
  const runtime = path.join(resources, "python");
  const dependencyDir = path.join(runtime, "site-packages");
  const unpack = (source, destination) => run(python, ["-m", "zipfile", "-e", source, destination]);
  unpack(archives[0], output);
  fs.renameSync(path.join(output, "electron.exe"), path.join(output, "FlameSense.exe"));
  fs.mkdirSync(appDir, { recursive: true });
  fs.writeFileSync(path.join(appDir, "package.json"), JSON.stringify({
    name: manifest.name, productName: "FlameSense", version: manifest.version, main: manifest.main,
  }, null, 2));
  fs.cpSync(path.join(root, "electron"), path.join(appDir, "electron"), { recursive: true });
  fs.cpSync(path.join(root, "backend", "app"), path.join(resources, "backend", "app"), {
    recursive: true, filter: source => !/(^|[\\/])__pycache__([\\/]|$)|\.pyc$/.test(source),
  });
  fs.cpSync(path.join(root, "frontend", "dist"), path.join(resources, "frontend", "dist"), {
    recursive: true, filter: source => !source.endsWith(".map"),
  });
  unpack(archives[1], runtime);
  fs.writeFileSync(path.join(runtime, "python313._pth"), "python313.zip\r\n.\r\nsite-packages\r\n..\\backend\r\n");
  run(python, ["-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--no-index", "--no-deps",
    "--only-binary=:all:", "--no-compile", "--platform", "win_amd64", "--python-version", "3.13",
    "--implementation", "cp", "--target", dependencyDir, ...wheelFiles]);
  const ffmpegExtract = path.join(buildRoot, "ffmpeg-extract");
  fs.mkdirSync(ffmpegExtract);
  run("tar.exe", ["-xf", archives[2], "-C", ffmpegExtract]);
  const ffmpegBuild = fs.readdirSync(ffmpegExtract, { withFileTypes: true }).find(entry => entry.isDirectory());
  if (!ffmpegBuild) throw new Error("FFmpeg 归档中没有发行目录。");
  const ffmpegSource = path.join(ffmpegExtract, ffmpegBuild.name);
  const ffmpegDestination = path.join(resources, "ffmpeg");
  fs.mkdirSync(ffmpegDestination, { recursive: true });
  for (const [source, dest] of [["bin/ffmpeg.exe", "ffmpeg.exe"], ["LICENSE", "LICENSE"], ["README.txt", "README.txt"]]) {
    fs.copyFileSync(path.join(ffmpegSource, source), path.join(ffmpegDestination, dest));
  }
  const signed = signWindowsArtifact(path.join(output, "FlameSense.exe"));
  fs.writeFileSync(path.join(output, "BUILD-INFO.json"), JSON.stringify({
    app: manifest.version, electron: electronVersion, python: pythonVersion, ffmpeg: ffmpegBuild.name,
    assets: assets.map(([file, source, sha256]) => ({ file, source, sha256 })), wheels, signed,
  }, null, 2));
  run(path.join(runtime, "python.exe"), ["-B", "-c", "import fastapi, uvicorn, cv2, app.main; print(cv2.__version__)"], {
    env: { ...process.env, FLAMESENSE_HOME: path.join(buildRoot, "probe-data") },
  });
  run(path.join(ffmpegDestination, "ffmpeg.exe"), ["-version"]);
  console.log(`内测目录：${output}`);
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
