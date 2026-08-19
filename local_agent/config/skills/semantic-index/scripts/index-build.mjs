#!/usr/bin/env node
// Строит эмбеддинг-индекс по папке с текстами (1-я ступень RAG).
// Использование:
//   node index-build.mjs --dir "C:/папка" [--out индекс.json] [--chunk 1500] [--ext .txt,.md]
// Ключ: env OPENCLAW_BRIDGE_API_KEY. Зависимостей нет (Node 18+).

import { readFileSync, writeFileSync, existsSync, readdirSync, statSync } from 'node:fs';
import { join, extname, relative } from 'node:path';

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';
const EMB_URL = process.env.CIFRA_EMBED_URL || 'https://bridge-back.admlr.lipetsk.ru/api/v1/embeddings';
// Значения по умолчанию щадящие: WAF Моста блокирует по частоте запросов.
// Если ловишь 403 — уменьши --batch и увеличь --pause.
const BATCH = parseInt(process.argv.includes('--batch') ? process.argv[process.argv.indexOf('--batch') + 1] : '16', 10);
const PAUSE = parseInt(process.argv.includes('--pause') ? process.argv[process.argv.indexOf('--pause') + 1] : '3500', 10);

function arg(n, d) {
  const i = process.argv.indexOf('--' + n);
  if (i === -1) return d;
  const v = process.argv[i + 1];
  return (v === undefined || v.startsWith('--')) ? true : v;
}
const die = (m) => { console.error('ОШИБКА: ' + m); process.exit(1); };
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

const dir = arg('dir');
const apiKey = arg('api-key', process.env.OPENCLAW_BRIDGE_API_KEY);
const chunkSize = parseInt(arg('chunk', '1500'), 10);
const exts = String(arg('ext', '.txt,.md')).split(',').map(s => s.trim().toLowerCase());
const outFile = (arg('out') && arg('out') !== true) ? String(arg('out')) : join(String(dir || '.'), '.semantic-index.json');

if (!dir || dir === true) die('нужен --dir <папка с текстами>');
if (!existsSync(dir)) die('папка не найдена: ' + dir);
if (!apiKey) die('нет ключа: задай OPENCLAW_BRIDGE_API_KEY');

// ---------- собираем файлы ----------
function walk(d, acc = []) {
  for (const name of readdirSync(d)) {
    if (name.startsWith('.') || name === 'node_modules') continue;
    const p = join(d, name);
    const st = statSync(p);
    if (st.isDirectory()) walk(p, acc);
    else if (exts.includes(extname(name).toLowerCase())) acc.push(p);
  }
  return acc;
}
const files = walk(dir);
if (!files.length) die(`в папке нет файлов с расширениями ${exts.join(', ')}`);
console.error(`[index] файлов: ${files.length}`);

// ---------- режем на фрагменты ----------
function chunk(text) {
  const parts = text.split(/(?<=[.!?…])\s+|\n{2,}/).map(s => s.trim()).filter(Boolean);
  const out = []; let buf = '';
  for (const p of parts) {
    if ((buf + ' ' + p).length > chunkSize && buf) { out.push(buf.trim()); buf = p; }
    else { buf = buf ? buf + ' ' + p : p; }
  }
  if (buf.trim()) out.push(buf.trim());
  return out;
}

const items = [];
for (const f of files) {
  const text = readFileSync(f, 'utf8');
  chunk(text).forEach((t, n) => items.push({ file: relative(dir, f), chunk: n + 1, text: t }));
}
console.error(`[index] фрагментов: ${items.length}`);

// ---------- эмбеддинги ----------
async function embed(texts, attempt = 1) {
  let res;
  try {
    res = await fetch(EMB_URL, {
      method: 'POST',
      headers: { 'X-API-Key': apiKey, 'User-Agent': UA, 'Content-Type': 'application/json' },
      body: JSON.stringify({ model: 'cifra48/embedding', input: texts, task: 'retrieval.passage', dimensions: 1024, normalized: true }),
    });
  } catch (e) {
    if (attempt < 5) { console.error(`\n[index] сеть не ответила (попытка ${attempt}), повтор...`); await sleep(3000 * attempt); return embed(texts, attempt + 1); }
    die('Мост недоступен: ' + (e.cause?.code || e.message) +
        '\n       Посчитанное сохранено — просто запусти команду ещё раз, продолжит с места обрыва.');
  }
  // WAF Моста режет частые запросы (403/429) — ждём и пробуем снова
  if ((res.status === 403 || res.status === 429) && attempt < 6) {
    const wait = 5000 * attempt;
    console.error(`\n[index] WAF придержал запрос (HTTP ${res.status}), жду ${wait/1000}с и повторяю...`);
    await sleep(wait);
    return embed(texts, attempt + 1);
  }
  if (!res.ok) {   // Мост отвечает 201, а не 200
    const t = await res.text().catch(() => '');
    die(`Мост вернул HTTP ${res.status}. ${t.slice(0, 200).replace(/<[^>]+>/g, ' ')}` +
        (res.status === 403 ? '\n       WAF блокирует по частоте — подожди 5-10 минут и запусти снова, продолжит с места обрыва.' : ''));
  }
  const j = await res.json();
  return (j.data || []).sort((a, b) => a.index - b.index).map(d => d.embedding);
}

// ---------- возобновление: подхватываем уже посчитанное ----------
// Мост нестабилен (403 от WAF, обрывы связи), поэтому пишем индекс по ходу дела.
// Повторный запуск досчитывает только недостающие фрагменты.
const done = new Map();
if (existsSync(outFile)) {
  try {
    const prev = JSON.parse(readFileSync(outFile, 'utf8'));
    for (const it of prev.items || []) done.set(`${it.file}#${it.chunk}`, it.vec);
    if (done.size) console.error(`[index] найден прежний индекс: ${done.size} фрагментов уже посчитано`);
  } catch { /* битый файл — считаем заново */ }
}

const packed = items.map(it => ({ ...it, vec: done.get(`${it.file}#${it.chunk}`) || null }));
const todo = packed.filter(p => !p.vec);
if (!todo.length) console.error('[index] всё уже посчитано, обновляю файл');

const save = () => writeFileSync(outFile, JSON.stringify({
  model: 'cifra48/embedding', dim: 1024, chunkSize, files: files.length,
  complete: packed.every(p => p.vec),
  items: packed.filter(p => p.vec),
}), 'utf8');

for (let i = 0; i < todo.length; i += BATCH) {
  const batch = todo.slice(i, i + BATCH);
  process.stderr.write(`[index] эмбеддинги ${Math.min(i + BATCH, todo.length)}/${todo.length}...\r`);
  const vs = await embed(batch.map(x => x.text));
  batch.forEach((b, k) => { b.vec = Buffer.from(new Float32Array(vs[k]).buffer).toString('base64'); });
  save();                                              // прогресс на диск после каждой пачки
  if (i + BATCH < todo.length) await sleep(PAUSE);      // не злим WAF частотой
}
process.stderr.write(' '.repeat(50) + '\r');
save();

const mb = (statSync(outFile).size / 1048576).toFixed(1);
console.error(`[index] готово: ${items.length} фрагментов из ${files.length} файлов -> ${outFile} (${mb} МБ)`);
console.log(outFile);
