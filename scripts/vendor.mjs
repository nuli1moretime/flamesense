// 文件职责：从本机 npm 缓存恢复固定版本的依赖，供离线开发构建。
// Offline dependency installer.
//
// 可选的离线兼容入口。标准构建使用 npm ci；离线时通过 FLAME_NPM_CACHE 指定已有缓存。
//
// Usage: node scripts/vendor.mjs [--force]

import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const NM = path.join(ROOT, "node_modules");

const REGISTRY = "https://cdn.npmmirror.com/packages";

const PACKAGES = [
  { name: "react", version: "19.2.6" },
  { name: "react-dom", version: "19.2.6" },
  { name: "scheduler", version: "0.27.0" },
  { name: "typescript", version: "5.9.3" },
  { name: "esbuild", version: "0.28.0" },
  { name: "@esbuild/win32-x64", version: "0.28.0" },
  { name: "@types/react", version: "19.2.14" },
  { name: "@types/react-dom", version: "19.2.3" },
  { name: "csstype", version: "3.2.3" },
];

function cacheRoots() {
  const roots = [];
  if (process.env.FLAME_NPM_CACHE) roots.push(process.env.FLAME_NPM_CACHE);
  if (process.env.NPM_CACHE) roots.push(process.env.NPM_CACHE);
  roots.push(path.join(process.env.LOCALAPPDATA || "", "npm-cache"));
  return roots.filter((r) => r && fs.existsSync(path.join(r, "_cacache", "index-v5")));
}

function tarballUrl(pkg) {
  // The mirror percent-encodes the scope marker but keeps scope separators.
  const name = pkg.name.replace("@", "%40");
  const file = pkg.name.startsWith("@") ? pkg.name.split("/")[1] : pkg.name;
  return `${REGISTRY}/${name}/${pkg.version}/${file}-${pkg.version}.tgz`;
}

// 将包完整性字段映射到 npm 内容寻址缓存中的文件路径。缓存缺失时由调用方报告依赖准备失败。
function integrityToFile(integrity) {
  const m = /^sha512-(.+)$/.exec(integrity || "");
  if (!m) return null;
  const hex = Buffer.from(m[1], "base64").toString("hex");
  return path.join("content-v2", "sha512", hex.slice(0, 2), hex.slice(2, 4), hex.slice(4));
}

// index-v5 stores one JSON object per line; the cache key is what npm used for
// the HTTP request, so it maps 1:1 onto the tarball URL.
function buildIndex(cacheRoot) {
  const index = new Map();
  const indexPath = path.join(cacheRoot, "_cacache", "index-v5");
  const stack = [indexPath];
  while (stack.length) {
    const dir = stack.pop();
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        stack.push(full);
        continue;
      }
      const lines = fs.readFileSync(full, "utf8").split("\n");
      for (const rawLine of lines) {
        if (!rawLine.trim()) continue;
        // Each record is "<sha1-of-key>\t<json>".
        const tab = rawLine.indexOf("\t");
        let record;
        try {
          record = JSON.parse(tab === -1 ? rawLine : rawLine.slice(tab + 1));
        } catch {
          continue;
        }
        const key = record.key || "";
        const prefix = "make-fetch-happen:request-cache:";
        if (key.startsWith(prefix) && record.integrity) {
          index.set(key.slice(prefix.length), record.integrity);
        }
      }
    }
  }
  return index;
}

// 从缓存归档提取包内容。路径检查保证归档条目留在当前依赖目录内。
function extractTarGz(buffer, destDir) {
  const tar = zlib.gunzipSync(buffer);
  let offset = 0;
  let prefixName = "";
  let longName = "";
  const written = new Set();

  const readString = (buf, start, len) => {
    const slice = buf.subarray(start, start + len);
    const end = slice.indexOf(0);
    return slice.subarray(0, end === -1 ? slice.length : end).toString("utf8");
  };

  while (offset + 512 <= tar.length) {
    const header = tar.subarray(offset, offset + 512);
    if (header.every((b) => b === 0)) {
      offset += 512;
      continue;
    }
    const name = readString(header, 0, 100);
    const sizeRaw = readString(header, 124, 12).trim();
    const size = parseInt(sizeRaw || "0", 8);
    const typeflag = String.fromCharCode(header[156] || 48);
    const linkname = readString(header, 157, 100);
    const prefix = readString(header, 345, 155);
    const dataStart = offset + 512;
    const data = tar.subarray(dataStart, dataStart + size);
    offset = dataStart + Math.ceil(size / 512) * 512;

    if (typeflag === "x" || typeflag === "g") {
      const pax = data.toString("utf8");
      const m = /(\d+) path=([^\n]+)\n/.exec(pax);
      if (m) longName = m[2];
      continue;
    }
    if (typeflag === "L") {
      longName = readString(data, 0, data.length);
      continue;
    }

    const fullName = (longName || (prefix ? `${prefix}/${name}` : name)).replace(/\\/g, "/");
    longName = "";
    if (!fullName) continue;
    const parts = fullName.split("/").filter(Boolean);
    if (parts[0] === "package") parts.shift();
    if (!parts.length) continue;
    const target = path.join(destDir, ...parts);
    if (!target.startsWith(destDir)) continue;

    if (typeflag === "5" || fullName.endsWith("/")) {
      fs.mkdirSync(target, { recursive: true });
    } else if (typeflag === "2") {
      // symlink: only used for bin shims inside some packages; recreate relatively
      try {
        fs.mkdirSync(path.dirname(target), { recursive: true });
        fs.symlinkSync(linkname, target);
      } catch {
        /* ignore */
      }
    } else {
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.writeFileSync(target, data);
      written.add(target);
    }
  }
  return written;
}

function copyDir(from, to) {
  fs.mkdirSync(to, { recursive: true });
  for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
    const src = path.join(from, entry.name);
    const dst = path.join(to, entry.name);
    if (entry.isDirectory()) copyDir(src, dst);
    else fs.copyFileSync(src, dst);
  }
}

// Some registry mirrors pack scoped packages as "<name>/..." instead of the
// npm-standard "package/..." root. Flatten that one wrapper level.
function normalizePackageDir(dest) {
  if (fs.existsSync(path.join(dest, "package.json"))) return;
  const dirs = fs
    .readdirSync(dest, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name);
  if (dirs.length !== 1) return;
  const inner = path.join(dest, dirs[0]);
  if (!fs.existsSync(path.join(inner, "package.json"))) return;
  const temp = `${dest}__flatten`;
  fs.renameSync(inner, temp);
  fs.rmdirSync(dest);
  fs.renameSync(temp, dest);
}

function main() {
  const force = process.argv.includes("--force");
  const roots = cacheRoots();
  if (!roots.length) {
    console.error("No npm cache with _cacache/index-v5 found. Set FLAME_NPM_CACHE.");
    process.exit(1);
  }
  let index = new Map();
  for (const root of roots) {
    console.log(`[vendor] indexing cache: ${root}`);
    for (const [k, v] of buildIndex(root)) index.set(k, { integrity: v, root });
  }
  console.log(`[vendor] ${index.size} cached HTTP entries`);

  fs.mkdirSync(NM, { recursive: true });
  const results = [];

  for (const pkg of PACKAGES) {
    const dest = path.join(NM, ...pkg.name.split("/"));
    const marker = path.join(dest, "package.json");
    if (!force && fs.existsSync(marker)) {
      const meta = JSON.parse(fs.readFileSync(marker, "utf8"));
      if (meta.version === pkg.version) {
        results.push({ ...pkg, status: "cached" });
        continue;
      }
    }
    const url = tarballUrl(pkg);
    const hit = index.get(url);
    if (!hit) {
      results.push({ ...pkg, status: "MISSING", url });
      continue;
    }
    const file = path.join(hit.root, "_cacache", integrityToFile(hit.integrity) || "");
    if (!fs.existsSync(file)) {
      results.push({ ...pkg, status: "MISSING-CONTENT", url, file });
      continue;
    }
    const tmp = path.join(NM, `.tmp-${pkg.name.replace(/[/@]/g, "_")}-${Date.now()}`);
    fs.mkdirSync(tmp, { recursive: true });
    extractTarGz(fs.readFileSync(file), tmp);
    fs.rmSync(dest, { recursive: true, force: true });
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    copyDir(tmp, dest);
    normalizePackageDir(dest);
    fs.rmSync(tmp, { recursive: true, force: true });
    results.push({ ...pkg, status: "installed", bytes: fs.statSync(file).size });
  }

  for (const r of results) {
    console.log(`[vendor] ${r.status.padEnd(15)} ${r.name}@${r.version}${r.url ? " " + r.url : ""}`);
  }
  const failed = results.filter((r) => r.status.startsWith("MISSING"));

  // esbuild's JS package resolves its native binary via the optional dependency.
  const esbuildManifest = path.join(NM, "esbuild", "package.json");
  if (fs.existsSync(esbuildManifest)) {
    const esbuildPkg = JSON.parse(fs.readFileSync(esbuildManifest, "utf8"));
    esbuildPkg.optionalDependencies = {
      ...(esbuildPkg.optionalDependencies || {}),
      "@esbuild/win32-x64": "0.28.0",
    };
    fs.writeFileSync(esbuildManifest, JSON.stringify(esbuildPkg, null, 2));
  }

  // @types/react-dom declares a peer dependency on @types/react; nothing to do
  // at runtime, but keep the tree self-describing.
  fs.writeFileSync(
    path.join(NM, ".flame-vendor.json"),
    JSON.stringify({ generatedAt: new Date().toISOString(), packages: results }, null, 2)
  );

  if (failed.length) {
    console.error(`[vendor] ${failed.length} package(s) unavailable in the local cache.`);
    console.error("[vendor] Electron is expected to be missing on this machine; see docs/DECISIONS.md.");
    process.exitCode = 1;
  }
}

main();
