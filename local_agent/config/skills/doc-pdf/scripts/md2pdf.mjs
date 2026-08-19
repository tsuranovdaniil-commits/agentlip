#!/usr/bin/env node
// Markdown -> аккуратный PDF (через headless Chrome/Edge). Зависимостей нет.
// Использование:
//   node md2pdf.mjs --in doc.md [--out doc.pdf] [--title "Заголовок"] [--html]
// Поддержка: заголовки, списки, таблицы, цитаты, код, жирный/курсив, ссылки, ---

import { readFileSync, writeFileSync, existsSync, unlinkSync } from 'node:fs';
import { basename, extname, dirname, join, resolve } from 'node:path';
import { spawnSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { randomUUID } from 'node:crypto';

function arg(n, d) {
  const i = process.argv.indexOf('--' + n);
  if (i === -1) return d;
  const v = process.argv[i + 1];
  return (v === undefined || v.startsWith('--')) ? true : v;
}
const die = (m) => { console.error('ОШИБКА: ' + m); process.exit(1); };

const inFile = arg('in');
if (!inFile || inFile === true) die('нужен --in <файл.md>');
if (!existsSync(inFile)) die('файл не найден: ' + inFile);

const outFile = (arg('out') && arg('out') !== true)
  ? String(arg('out'))
  : join(dirname(resolve(inFile)), basename(inFile, extname(inFile)) + '.pdf');

const md = readFileSync(inFile, 'utf8');

// ---------- инлайн-разметка ----------
const esc = (s) => s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
function inline(s) {
  let t = esc(s);
  t = t.replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`);
  t = t.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  t = t.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
  t = t.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, '<a href="$2">$1</a>');
  return t;
}
const cell = (c) => inline(c.trim());

// ---------- блочный парсер ----------
const lines = md.split(/\r?\n/);
const out = [];
let i = 0, inCode = false, codeBuf = [];

function closeList(stack) { while (stack.length) out.push(stack.pop()); }
const listStack = [];

while (i < lines.length) {
  const line = lines[i];

  // блок кода
  if (/^```/.test(line)) {
    if (!inCode) { inCode = true; codeBuf = []; }
    else { inCode = false; closeList(listStack); out.push(`<pre><code>${esc(codeBuf.join('\n'))}</code></pre>`); }
    i++; continue;
  }
  if (inCode) { codeBuf.push(line); i++; continue; }

  // таблица (| ... | со строкой-разделителем)
  if (/^\s*\|/.test(line) && /^\s*\|[\s:|-]+\|?\s*$/.test(lines[i + 1] || '')) {
    closeList(listStack);
    const head = line.trim().replace(/^\||\|$/g, '').split('|');
    i += 2;
    const rows = [];
    while (i < lines.length && /^\s*\|/.test(lines[i])) {
      rows.push(lines[i].trim().replace(/^\||\|$/g, '').split('|'));
      i++;
    }
    out.push('<table><thead><tr>' + head.map(h => `<th>${cell(h)}</th>`).join('') + '</tr></thead><tbody>' +
      rows.map(r => '<tr>' + r.map(c => `<td>${cell(c)}</td>`).join('') + '</tr>').join('') +
      '</tbody></table>');
    continue;
  }

  // заголовки
  const h = line.match(/^(#{1,4})\s+(.*)$/);
  if (h) { closeList(listStack); out.push(`<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`); i++; continue; }

  // горизонтальная линия
  if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { closeList(listStack); out.push('<hr>'); i++; continue; }

  // цитата
  if (/^\s*>\s?/.test(line)) {
    closeList(listStack);
    const buf = [];
    while (i < lines.length && /^\s*>\s?/.test(lines[i])) { buf.push(lines[i].replace(/^\s*>\s?/, '')); i++; }
    out.push(`<blockquote>${inline(buf.join(' '))}</blockquote>`);
    continue;
  }

  // списки (с вложенностью по отступу)
  const li = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
  if (li) {
    const depth = Math.floor(li[1].replace(/\t/g, '    ').length / 2);
    const ordered = /\d/.test(li[2]);
    const tag = ordered ? 'ol' : 'ul';
    while (listStack.length > depth + 1) out.push(listStack.pop());
    if (listStack.length < depth + 1) { out.push(`<${tag}>`); listStack.push(`</${tag}>`); }
    out.push(`<li>${inline(li[3])}</li>`);
    i++; continue;
  }

  // пустая строка
  if (!line.trim()) { closeList(listStack); i++; continue; }

  // абзац
  const buf = [];
  while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|\s*\||\s*>|\s*([-*+]|\d+[.)])\s)/.test(lines[i])) {
    buf.push(lines[i]); i++;
  }
  closeList(listStack);
  out.push(`<p>${inline(buf.join(' '))}</p>`);
}
closeList(listStack);

// заголовок документа: --title, иначе первый H1, иначе имя файла
let title = arg('title');
if (!title || title === true) {
  const m = md.match(/^#\s+(.+)$/m);
  title = m ? m[1].trim() : basename(inFile, extname(inFile));
}

const html = `<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>${esc(title)}</title>
<style>
  @page { size: A4; margin: 18mm 16mm 20mm 16mm; }
  * { box-sizing: border-box; }
  body { font-family: "Segoe UI","Helvetica Neue",Arial,"DejaVu Sans",sans-serif;
         font-size: 10.5pt; line-height: 1.55; color: #1a1a1a; margin: 0; }
  h1 { font-size: 19pt; margin: 0 0 4pt; padding-bottom: 6pt; border-bottom: 2.5pt solid #0B4C8C; color: #0B4C8C; }
  h2 { font-size: 13.5pt; margin: 18pt 0 6pt; color: #0B4C8C; page-break-after: avoid; }
  h3 { font-size: 11.5pt; margin: 13pt 0 4pt; color: #24425f; page-break-after: avoid; }
  h4 { font-size: 10.5pt; margin: 10pt 0 3pt; color: #40566d; page-break-after: avoid; }
  p { margin: 0 0 7pt; text-align: justify; }
  ul, ol { margin: 0 0 8pt; padding-left: 20pt; }
  li { margin: 0 0 3pt; }
  li > ul, li > ol { margin-top: 3pt; }
  table { width: 100%; border-collapse: collapse; margin: 8pt 0 12pt; font-size: 9.5pt; page-break-inside: avoid; }
  th { background: #0B4C8C; color: #fff; text-align: left; padding: 5pt 7pt; font-weight: 600; }
  td { border-bottom: 0.5pt solid #d5dde5; padding: 5pt 7pt; vertical-align: top; }
  tbody tr:nth-child(even) { background: #f5f8fb; }
  blockquote { margin: 8pt 0; padding: 6pt 12pt; border-left: 3pt solid #0B4C8C;
               background: #f5f8fb; color: #33475b; }
  code { font-family: Consolas,"Courier New",monospace; font-size: 9.5pt;
         background: #eef2f6; padding: 1pt 4pt; border-radius: 3px; }
  pre { background: #f5f8fb; border: 0.5pt solid #d5dde5; border-radius: 4px;
        padding: 8pt 10pt; overflow-x: auto; page-break-inside: avoid; }
  pre code { background: none; padding: 0; }
  hr { border: none; border-top: 0.5pt solid #ccd6e0; margin: 14pt 0; }
  a { color: #0B4C8C; text-decoration: none; }
  strong { color: #06325e; }
</style></head><body>
${out.join('\n')}
</body></html>`;

if (arg('html', false)) {
  const hp = outFile.replace(/\.pdf$/i, '.html');
  writeFileSync(hp, html, 'utf8');
  console.log(hp);
  process.exit(0);
}

// ---------- рендер в PDF через headless Chrome/Edge ----------
const CANDIDATES = [
  process.env.CHROME_PATH,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/microsoft-edge',
].filter(Boolean);
const chrome = CANDIDATES.find(p => existsSync(p));
if (!chrome) die('не найден Chrome/Edge для рендера PDF. Задай CHROME_PATH или используй --html');

const tmpHtml = join(tmpdir(), `md2pdf-${randomUUID()}.html`);
writeFileSync(tmpHtml, html, 'utf8');
const fileUrl = 'file:///' + tmpHtml.replace(/\\/g, '/');

const r = spawnSync(chrome, [
  '--headless', '--disable-gpu', '--no-sandbox', '--no-pdf-header-footer',
  `--print-to-pdf=${outFile}`, fileUrl,
], { encoding: 'utf8', timeout: 120000 });

try { unlinkSync(tmpHtml); } catch {}
if (!existsSync(outFile)) die('Chrome не создал PDF. ' + (r.stderr || '').slice(0, 300));
console.log(outFile);
