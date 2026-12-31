#!/usr/bin/env node
/**
 * 用 headless Chrome + DevTools Protocol 驱动 easyeda-viewer，把 .eprj3/.zip 工程导出为 SVG/PNG。
 *
 * 为什么需要它：easyeda-viewer 是纯浏览器端解析的，单文件 HTML，无头环境下
 * 也能跑（rAF 正常），适合在 CI/命令行里截图评审，而不必打开嘉立创 EDA 客户端。
 *
 * 前置：
 *   - Node >= 18（内置 fetch / WebSocket）
 *   - 本机安装 Chrome 或 Edge（脚本自动探测常见路径，也可用 CHROME_PATH 指定）
 *
 * 用法：
 *   node tools/viewer_export.mjs --zip ../blank-eprj3.zip --out out.svg
 *   node tools/viewer_export.mjs --project <工程文件夹> --out out.png --format png
 *
 * 说明：viewer 只能读 EasyEDA 原生工程（.eprj3 目录 / .zip / .epro2 / .esch2 等），
 * 不能读我们自己的 design.json。要预览本项目的设计稿，请用 `--html` 生成的 Web 原理图。
 */

import { spawn } from "node:child_process";
import { readFileSync, existsSync, writeFileSync, mkdirSync } from "node:fs";
import { resolve, dirname, extname } from "node:path";
import { fileURLToPath } from "node:url";
import http from "node:http";
import { createServer } from "node:http";

const __dirname = dirname(fileURLToPath(import.meta.url));

function arg(name, def) {
  const i = process.argv.indexOf("--" + name);
  if (i < 0) return def;
  return process.argv[i + 1];
}

const zipPath = arg("zip");
const projDir = arg("project");
const outPath = arg("out", "viewer-export.svg");
const format = arg("format", "svg");

if (!zipPath && !projDir) {
  console.error("用法: node tools/viewer_export.mjs --zip <工程.zip> | --project <工程目录> [--out out.svg] [--format svg|png]");
  process.exit(2);
}

// ---------------------------------------------------------------- 找 Chrome
function findChrome() {
  const env = process.env.CHROME_PATH;
  if (env && existsSync(env)) return env;
  const cands = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium",
    "/usr/bin/chromium-browser", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ];
  for (const c of cands) if (existsSync(c)) return c;
  throw new Error("未找到 Chrome/Edge，请用环境变量 CHROME_PATH 指定");
}

// ------------------------------------------------------------- 读工程为文件列表
function collectProject(dir) {
  const out = [];
  const walk = (d, prefix) => {
    for (const ent of readdirSyncSafe(d)) {
      const p = resolve(d, ent);
      if (statSyncSafe(p).isDirectory()) walk(p, prefix ? prefix + "/" + ent : ent);
      else out.push({ name: prefix ? prefix + "/" + ent : ent, dataBase64: readFileSync(p).toString("base64") });
    }
  };
  walk(dir, "");
  return out;
}
import { readdirSync, statSync } from "node:fs";
const readdirSyncSafe = (d) => readdirSync(d, { withFileTypes: false });
const statSyncSafe = (p) => statSync(p);

// zip 解析：用 Node 内置 zlib + 手写 EOCD（或直接用系统 unzip 不可靠）。
// 简化：用 python 已可解压；这里直接用 npm 无依赖的解析太脆，改用 Node 的
// 一个极简 ZIP reader（仅 STORED/DEFLATE）。
import zlib from "node:zlib";
function readZip(buf) {
  // 找 EOCD
  let eocd = -1;
  for (let i = buf.length - 22; i >= 0; i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error("不是有效 zip");
  const count = buf.readUInt16LE(eocd + 10);
  let off = buf.readUInt32LE(eocd + 16);
  const files = [];
  for (let k = 0; k < count; k++) {
    if (buf.readUInt32LE(off) !== 0x02014b50) break;
    const method = buf.readUInt16LE(off + 10);
    const compSize = buf.readUInt32LE(off + 20);
    const nameLen = buf.readUInt16LE(off + 28);
    const extraLen = buf.readUInt16LE(off + 30);
    const commentLen = buf.readUInt16LE(off + 32);
    const localOff = buf.readUInt32LE(off + 42);
    const name = buf.toString("utf8", off + 46, off + 46 + nameLen);
    off += 46 + nameLen + extraLen + commentLen;
    if (name.endsWith("/")) continue;
    const lNameLen = buf.readUInt16LE(localOff + 26);
    const lExtraLen = buf.readUInt16LE(localOff + 28);
    const dataStart = localOff + 30 + lNameLen + lExtraLen;
    const comp = buf.subarray(dataStart, dataStart + compSize);
    const data = method === 0 ? comp : zlib.inflateRawSync(comp);
    files.push({ name, dataBase64: data.toString("base64") });
  }
  return files;
}

// ------------------------------------------------------------- 启动本地 HTTP 服务
const viewerHtml = resolve(__dirname, "../web/easyeda-viewer.html");
const embedHtml = resolve(__dirname, "../web/viewer-embed.html");
if (!existsSync(viewerHtml)) throw new Error("缺少 web/easyeda-viewer.html");

const server = createServer((req, res) => {
  const url = req.url === "/" ? "/viewer-embed.html" : req.url;
  const file = url === "/viewer-embed.html" ? embedHtml : url === "/easyeda-viewer.html" ? viewerHtml : null;
  if (!file) { res.writeHead(404); res.end("not found"); return; }
  res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
  res.end(readFileSync(file));
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const port = server.address().port;

// ------------------------------------------------------------- 启动 Chrome
const chromePath = findChrome();
const userDataDir = resolve(__dirname, "../.chrome-profile");
const chrome = spawn(chromePath, [
  "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
  "--remote-debugging-port=0", "--user-data-dir=" + userDataDir,
  "--window-size=1400,900", "about:blank",
], { stdio: ["ignore", "pipe", "pipe"] });

function waitFor(fn, timeoutMs = 20000, interval = 200) {
  const t0 = Date.now();
  return new Promise((resolve, reject) => {
    const tick = async () => {
      try {
        const v = await fn();
        if (v) return resolve(v);
      } catch {}
      if (Date.now() - t0 > timeoutMs) return reject(new Error("超时"));
      setTimeout(tick, interval);
    };
    tick();
  });
}

// 从 chrome stderr 拿 ws 端点
let wsEndpoint = null;
chrome.stderr.on("data", (d) => {
  const m = String(d).match(/DevTools listening on (ws:\/\/\S+)/);
  if (m) wsEndpoint = m[1];
});

// ------------------------------------------------------------- 极简 CDP
class CDP {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result);
      }
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    this.ws.send(JSON.stringify(payload));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }
}

await waitFor(() => wsEndpoint, 20000, 100);
const ws = new WebSocket(wsEndpoint);
await new Promise((r, j) => { ws.addEventListener("open", r); ws.addEventListener("error", j); });
const cdp = new CDP(ws);

const { targetId } = await cdp.send("Target.createTarget", { url: `http://127.0.0.1:${port}/viewer-embed.html` });
const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });

await cdp.send("Runtime.enable", {}, sessionId);
await cdp.send("Page.enable", {}, sessionId);

// 等待页面内 iframe 的 viewer API 就绪
await waitFor(async () => {
  const r = await cdp.send("Runtime.evaluate", {
    expression: `(function(){ const v=document.getElementById('v'); return !!(v && v.contentWindow && v.contentWindow.easyedaViewer); })()`,
    returnByValue: true,
  }, sessionId);
  return r.result && r.result.value;
}, 20000);

// 注入工程文件并加载
const files = zipPath ? readZip(readFileSync(resolve(zipPath))) : collectProject(resolve(projDir));
const inject = `(async function(){
  const files = ${JSON.stringify(files)};
  const out = await window.loadProjectFiles(files);
  return JSON.stringify(out.map(d => ({ title: d.title, docType: d.docType })));
})()`;
const loaded = await cdp.send("Runtime.evaluate", { expression: inject, awaitPromise: true, returnByValue: true }, sessionId);
if (loaded.exceptionDetails) throw new Error("加载失败: " + JSON.stringify(loaded.exceptionDetails));
console.log("已加载:", loaded.result.value);

// 导出 SVG/PNG
const expo = `(async function(){
  const r = await window.exportCurrentSvg();
  return JSON.stringify({ format: r && r.format, width: r && r.width, height: r && r.height, dataURL: r && r.dataURL ? String(r.dataURL) : '' });
})()`;
const res = await cdp.send("Runtime.evaluate", { expression: expo, awaitPromise: true, returnByValue: true }, sessionId);
if (res.exceptionDetails) throw new Error("导出失败: " + JSON.stringify(res.exceptionDetails));
const out = JSON.parse(res.result.value);
console.log(`导出: format=${out.format} ${out.width}x${out.height}`);
const u = out.dataURL || "";
if (!u.startsWith("data:")) throw new Error("导出结果不是 dataURL: " + u.slice(0, 80));
let buf;
const m = /^data:([^;]+);base64,(.*)$/s.exec(u);
if (m) {
  buf = Buffer.from(m[2], "base64");
} else {
  // SVG 常见为 url-encoded dataURL
  buf = Buffer.from(decodeURIComponent(u.slice(u.indexOf(",") + 1)), "utf8");
}
mkdirSync(dirname(resolve(outPath)), { recursive: true });
writeFileSync(resolve(outPath), buf);
console.log(`已导出: ${outPath} (${buf.length} 字节)`);

await cdp.send("Target.closeTarget", { targetId });
ws.close();
chrome.kill();
server.close();
process.exit(0);
