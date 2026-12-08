// 文件职责：先进行 TypeScript 检查，再将前端入口与样式打包到 dist 目录。
// Deterministic frontend build: esbuild bundle + tsc type check.
// Uses spawnSync with inherited stdio because the DSH sandbox blocks the
// piped stdio that esbuild's JS API service needs.

import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "frontend", "dist");
const NODE = process.execPath;

const platformPkg = `@esbuild/${process.platform}-${process.arch}`;
const esbuildBin = path.join(
  ROOT,
  "node_modules",
  platformPkg,
  process.platform === "win32" ? "esbuild.exe" : "bin/esbuild",
);

function fail(message, code = 1) {
  console.error(`\n[build] ${message}`);
  process.exit(code);
}

if (!fs.existsSync(esbuildBin)) {
  fail(`esbuild binary missing (${esbuildBin}). Run: node scripts/vendor.mjs`);
}

// 先校验 TypeScript，再更新打包输出。类型失败时保留上次可用的前端产物。
const check = spawnSync(
  NODE,
  [path.join(ROOT, "node_modules", "typescript", "bin", "tsc"), "-p", "tsconfig.json"],
  { cwd: ROOT, stdio: "inherit" },
);
if (check.status !== 0) fail("TypeScript check failed");

fs.rmSync(DIST, { recursive: true, force: true });
fs.mkdirSync(DIST, { recursive: true });

const args = [
  path.join("frontend", "src", "main.tsx"),
  "--bundle",
  "--outfile=frontend/dist/app.js",
  "--jsx=automatic",
  "--target=chrome110",
  "--format=iife",
  "--sourcemap",
  "--minify",
  '--define:process.env.NODE_ENV="production"',
  "--log-level=warning",
];

const result = spawnSync(esbuildBin, args, { cwd: ROOT, stdio: "inherit" });
if (result.status !== 0) fail("esbuild bundle failed");

const indexSource = path.join(ROOT, "frontend", "index.html");
if (!fs.existsSync(indexSource)) fail("frontend/index.html missing");

// 入口页每次重新获取，文件内容变化时使用新 URL，避免桌面窗口沿用旧的脚本或样式缓存。
let indexHtml = fs.readFileSync(indexSource, "utf8");
for (const file of ["app.js", "app.css"]) {
  const content = fs.readFileSync(path.join(DIST, file));
  const fingerprint = createHash("sha256").update(content).digest("hex").slice(0, 16);
  const url = `/static/${file}`;
  indexHtml = indexHtml.replace(`"${url}"`, `"${url}?v=${fingerprint}"`);
}
fs.writeFileSync(path.join(DIST, "index.html"), indexHtml, "utf8");
const favicon = path.join(ROOT, "frontend", "favicon.svg");
if (fs.existsSync(favicon)) fs.copyFileSync(favicon, path.join(DIST, "favicon.svg"));

const assets = fs
  .readdirSync(DIST)
  .map((name) => `${name} ${(fs.statSync(path.join(DIST, name)).size / 1024).toFixed(1)} KB`);
console.log(`[build] dist ready:\n  ${assets.join("\n  ")}`);
