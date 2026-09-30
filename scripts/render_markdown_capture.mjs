#!/usr/bin/env node
// Deterministic Markdown -> self-contained HTML capture renderer.
// Produces the exact HTML consumed by a headless Chromium --screenshot run.
// Usage: node scripts/render_markdown_capture.cjs <guide.md> <out-dir>
// Writes <out-dir>/guide.html and <out-dir>/guide.sha256.

import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";

const [input, outDir] = process.argv.slice(2);
if (!input || !outDir) {
  process.stderr.write("usage: render_markdown_capture.cjs <guide.md> <out-dir>\n");
  process.exit(2);
}

const markdown = readFileSync(input, "utf8");
const sourceHash = createHash("sha256").update(markdown).digest("hex");
const escape = (value) =>
  value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const inline = (value) =>
  escape(value)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");

const blocks = [];
let inFence = false;
let fenceLanguage = "";
let fenceLines = [];
const closeFence = () => {
  if (!inFence) return;
  const opening = fenceLanguage ? `<pre data-lang="${escape(fenceLanguage)}"><code>` : "<pre><code>";
  blocks.push(`${opening}${escape(fenceLines.join("\n"))}</code></pre>`);
  inFence = false;
  fenceLanguage = "";
  fenceLines = [];
};

for (const line of markdown.split("\n")) {
  if (line.startsWith("```")) {
    if (inFence) closeFence();
    else {
      inFence = true;
      fenceLanguage = line.slice(3).trim();
    }
    continue;
  }
  if (inFence) {
    fenceLines.push(line);
    continue;
  }
  const heading = line.match(/^(#{1,6})\s+(.*)$/);
  if (heading) {
    const level = heading[1].length;
    blocks.push(`<h${level}>${inline(heading[2])}</h${level}>`);
    continue;
  }
  if (/^\s*[-*]\s+/.test(line)) {
    blocks.push(`<li>${inline(line.replace(/^\s*[-*]\s+/, ""))}</li>`);
    continue;
  }
  if (/^\s*\d+\.\s+/.test(line)) {
    blocks.push(`<li>${inline(line.replace(/^\s*\d+\.\s+/, ""))}</li>`);
    continue;
  }
  if (/^>\s?/.test(line)) {
    blocks.push(`<blockquote>${inline(line.replace(/^>\s?/, ""))}</blockquote>`);
    continue;
  }
  if (/^\s*\|.*\|\s*$/.test(line)) {
    const cells = line.trim().replace(/^\||\|$/g, "").split("|");
    blocks.push(`<tr>${cells.map((cell) => `<td>${inline(cell.trim())}</td>`).join("")}</tr>`);
    continue;
  }
  if (line.trim() === "" || /^[-|:\s]+$/.test(line)) continue;
  blocks.push(`<p>${inline(line)}</p>`);
}
closeFence();

const styles = [
  "body{font-family:Helvetica,Arial,sans-serif;font-size:15px;line-height:1.5;margin:0;padding:32px;color:#111;background:#fff}",
  "h1{font-size:30px;border-bottom:2px solid #222;padding-bottom:8px}",
  "h2{font-size:23px;margin-top:26px;border-bottom:1px solid #bbb;padding-bottom:5px}",
  "h3{font-size:19px;margin-top:20px}",
  'code,pre{font-family:"DejaVu Sans Mono",monospace;font-size:13px}',
  "pre{background:#f4f4f4;border:1px solid #ddd;padding:10px;white-space:pre-wrap;word-break:break-all}",
  "li{margin-left:22px}",
  "blockquote{border-left:4px solid #999;padding-left:12px;color:#444}",
  "td{border:1px solid #ccc;padding:5px 9px}",
  "tr:nth-child(even){background:#f6f6f6}",
  "footer{margin-top:26px;border-top:1px solid #999;padding-top:9px;font-size:12px;color:#444}",
].join("");

mkdirSync(outDir, { recursive: true });
const name = basename(input).replace(/\.md$/i, "");
writeFileSync(
  join(outDir, `${name}.html`),
  `<!doctype html><html><head><meta charset="utf-8"><style>${styles}</style></head>` +
    `<body>${blocks.join("")}<footer>source SHA-256: ${sourceHash}</footer></body></html>`,
);
writeFileSync(join(outDir, `${name}.sha256`), `${sourceHash}\n`);
process.stdout.write(`${sourceHash}\n`);
