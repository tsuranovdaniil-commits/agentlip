#!/usr/bin/env node
// Смысловой поиск и ранжирование через cifra48/rerank.
// Два режима:
//   1) поиск по файлу:   node rerank.mjs --query "про бюджет" --file запись.txt [--top 5]
//   2) ранжирование списка: node rerank.mjs --query "..." --docs-file docs.json [--top 3]
//      (docs.json — массив строк)
// Ключ: env OPENCLAW_BRIDGE_API_KEY или --api-key. Зависимостей нет (Node 18+).

import { readFileSync, existsSync } from 'node:fs';
import { basename } from 'node:path';

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';
const URL_RERANK = process.env.CIFRA_RERANK_URL || 'https://bridge-back.admlr.lipetsk.ru/api/v1/rerank';
const BATCH = 60;   // документов за один запрос

function arg(n, d) {
  const i = process.argv.indexOf('--' + n);
  if (i === -1) return d;
  const v = process.argv[i + 1];
  return (v === undefined || v.startsWith('--')) ? true : v;
}
const die = (m) => { console.error('ОШИБКА: ' + m); process.exit(1); };

const query = arg('query');
const file = arg('file');
const docsFile = arg('docs-file');
const apiKey = arg('api-key', process.env.OPENCLAW_BRIDGE_API_KEY);
const top = parseInt(arg('top', '5'), 10);
const chunkSize = parseInt(arg('chunk', '1500'), 10);
const asJson = arg('json', false);

if (!query || query === true) die('нужен --query "поисковый запрос"');
if (!apiKey) die('нет ключа: задай OPENCLAW_BRIDGE_API_KEY или --api-key');
if ((!file || file === true) && (!docsFile || docsFile === true)) die('нужен --file <текст> или --docs-file <json>');

// ---------- сбор документов ----------
let docs = [];
if (docsFile && docsFile !== true) {
  if (!existsSync(docsFile)) die('файл не найден: ' + docsFile);
  try { docs = JSON.parse(readFileSync(docsFile, 'utf8')); } catch (e) { die('docs-file не разобрался как JSON: ' + e.message); }
  if (!Array.isArray(docs)) die('docs-file должен содержать массив строк');
  docs = docs.map(String);
} else {
  if (!existsSync(file)) die('файл не найден: ' + file);
  const text = readFileSync(file, 'utf8');
  // режем по границам предложений, накапливая до chunkSize
  const parts = text.split(/(?<=[.!?…])\s+|\n{2,}/).map(s => s.trim()).filter(Boolean);
  let buf = '';
  for (const p of parts) {
    if ((buf + ' ' + p).length > chunkSize && buf) { docs.push(buf.trim()); buf = p; }
    else { buf = buf ? buf + ' ' + p : p; }
  }
  if (buf.trim()) docs.push(buf.trim());
  console.error(`[rerank] ${basename(file)}: ${text.length} символов -> ${docs.length} фрагментов по ~${chunkSize}`);
}
if (!docs.length) die('нечего ранжировать: документов ноль');

// ---------- запросы пачками ----------
async function rankBatch(batch, offset, attempt = 1) {
  let res;
  try {
    res = await fetch(URL_RERANK, {
      method: 'POST',
      headers: { 'X-API-Key': apiKey, 'User-Agent': UA, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        model: 'cifra48/rerank',
        query: String(query),
        documents: batch,
        top_n: Math.min(top, batch.length),
        return_documents: false,
      }),
    });
  } catch (e) {
    // сеть моргнула — пробуем ещё дважды, потом сдаёмся с понятным текстом
    if (attempt < 3) {
      console.error(`\n[rerank] сеть не ответила (попытка ${attempt}), повтор...`);
      await new Promise(r => setTimeout(r, 3000 * attempt));
      return rankBatch(batch, offset, attempt + 1);
    }
    die('Мост недоступен: ' + (e.cause?.code || e.message) + '. Проверь сеть/VPN до bridge-back.admlr.lipetsk.ru');
  }
  // Мост отвечает 201 (в документации указан 200) — принимаем любой 2xx
  if (!res.ok) {
    const t = await res.text().catch(() => '');
    const hint = { 401:'неверный API-ключ', 403:'заблокировано WAF (User-Agent)', 413:'слишком большой запрос — уменьши --chunk',
                   500:'ошибка на стороне Моста', 502:'прокси оборвал соединение' }[res.status] || '';
    die(`Мост вернул HTTP ${res.status}${hint ? '. ' + hint : ''}. ${t.slice(0,200)}`);
  }
  const data = await res.json();
  // индексы приходят локальные для пачки — приводим к глобальным
  return (data.results || []).map(r => ({ index: r.index + offset, score: r.score }));
}

const all = [];
for (let i = 0; i < docs.length; i += BATCH) {
  const batch = docs.slice(i, i + BATCH);
  process.stderr.write(`[rerank] пачка ${Math.floor(i/BATCH)+1}/${Math.ceil(docs.length/BATCH)}...\r`);
  all.push(...await rankBatch(batch, i));
}
process.stderr.write(' '.repeat(40) + '\r');

all.sort((a, b) => b.score - a.score);
const best = all.slice(0, top);

if (asJson) {
  console.log(JSON.stringify(best.map(r => ({ ...r, document: docs[r.index] })), null, 2));
  process.exit(0);
}

console.error(`[rerank] найдено ${best.length} наиболее релевантных из ${docs.length}`);
console.log(`# Поиск: «${query}»\n`);
best.forEach((r, n) => {
  console.log(`## ${n + 1}. Релевантность ${(r.score * 100).toFixed(1)}%  _(фрагмент ${r.index + 1} из ${docs.length})_\n`);
  console.log(docs[r.index] + '\n');
});
