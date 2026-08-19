#!/usr/bin/env node
// Двухступенчатый поиск по индексу: embedding (отбор) -> rerank (уточнение).
// Использование:
//   node search.mjs --query "что про бюджет" [--index индекс.json] [--top 5] [--pool 50]
// Ключ: env OPENCLAW_BRIDGE_API_KEY. Зависимостей нет (Node 18+).

import { readFileSync, existsSync } from 'node:fs';

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';
const EMB_URL    = process.env.CIFRA_EMBED_URL  || 'https://bridge-back.admlr.lipetsk.ru/api/v1/embeddings';
const RERANK_URL = process.env.CIFRA_RERANK_URL || 'https://bridge-back.admlr.lipetsk.ru/api/v1/rerank';

function arg(n, d) {
  const i = process.argv.indexOf('--' + n);
  if (i === -1) return d;
  const v = process.argv[i + 1];
  return (v === undefined || v.startsWith('--')) ? true : v;
}
const die = (m) => { console.error('ОШИБКА: ' + m); process.exit(1); };
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

const query = arg('query');
const apiKey = arg('api-key', process.env.OPENCLAW_BRIDGE_API_KEY);
const indexFile = String(arg('index', '.semantic-index.json'));
const top = parseInt(arg('top', '5'), 10);
const pool = parseInt(arg('pool', '20'), 10);   // больше 20 WAF Моста часто отбивает
const noRerank = arg('no-rerank', false);
const asJson = arg('json', false);

if (!query || query === true) die('нужен --query "запрос"');
if (!apiKey) die('нет ключа: задай OPENCLAW_BRIDGE_API_KEY');
if (!existsSync(indexFile)) die(`индекс не найден: ${indexFile}. Сначала собери его: node index-build.mjs --dir <папка>`);

const idx = JSON.parse(readFileSync(indexFile, 'utf8'));
if (!idx.items?.length) die('индекс пуст');

async function post(url, body, attempt = 1) {
  let res;
  try {
    res = await fetch(url, {
      method: 'POST',
      headers: { 'X-API-Key': apiKey, 'User-Agent': UA, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  } catch (e) {
    if (attempt < 5) { console.error(`[search] сеть не ответила (попытка ${attempt}), повтор...`); await sleep(3000 * attempt); return post(url, body, attempt + 1); }
    die('Мост недоступен: ' + (e.cause?.code || e.message));
  }
  // WAF Моста блокирует по частоте запросов — ждём и пробуем снова
  if ((res.status === 403 || res.status === 429) && attempt < 5) {
    const wait = 5000 * attempt;
    console.error(`[search] WAF придержал запрос (HTTP ${res.status}), жду ${wait / 1000}с...`);
    await sleep(wait);
    return post(url, body, attempt + 1);
  }
  if (!res.ok) {   // Мост отвечает 201, а не 200
    const t = await res.text().catch(() => '');
    die(`Мост вернул HTTP ${res.status}. ${t.slice(0, 200).replace(/<[^>]+>/g, ' ')}` +
        (res.status === 403 ? '\n       WAF блокирует по частоте — подожди несколько минут и повтори.' : ''));
  }
  return res.json();
}

// ---------- ступень 1: эмбеддинг запроса + косинус ----------
const qe = await post(EMB_URL, { model: 'cifra48/embedding', input: [String(query)], task: 'retrieval.query', dimensions: idx.dim || 1024, normalized: true });
const qv = qe.data?.[0]?.embedding;
if (!qv) die('не получил эмбеддинг запроса');

const scored = idx.items.map((it, i) => {
  const buf = Buffer.from(it.vec, 'base64');
  const v = new Float32Array(buf.buffer, buf.byteOffset, buf.length / 4);
  let dot = 0;                       // векторы нормализованы => косинус = скалярное произведение
  for (let k = 0; k < v.length; k++) dot += v[k] * qv[k];
  return { i, cos: dot };
});
scored.sort((a, b) => b.cos - a.cos);
const cand = scored.slice(0, Math.min(pool, scored.length));
console.error(`[search] ступень 1 (эмбеддинг): ${idx.items.length} -> ${cand.length} кандидатов`);

// ---------- ступень 2: rerank ----------
let best;
if (noRerank || cand.length <= top) {
  best = cand.slice(0, top).map(c => ({ ...idx.items[c.i], score: c.cos, stage: 'embedding' }));
} else {
  // WAF Моста отбивает крупные тела запроса (403), поэтому rerank шлём мелкими пачками
  const RB = parseInt(arg('rerank-batch', '10'), 10);
  const acc = [];
  for (let i = 0; i < cand.length; i += RB) {
    const slice = cand.slice(i, i + RB);
    const rr = await post(RERANK_URL, {
      model: 'cifra48/rerank', query: String(query),
      documents: slice.map(c => idx.items[c.i].text),
      top_n: Math.min(top, slice.length), return_documents: false,
    });
    acc.push(...(rr.results || []).map(r => ({ i: slice[r.index].i, score: r.score })));
    if (i + RB < cand.length) await sleep(1200);
  }
  acc.sort((a, b) => b.score - a.score);
  best = acc.slice(0, top).map(r => ({ ...idx.items[r.i], score: r.score, stage: 'rerank' }));
  console.error(`[search] ступень 2 (rerank): ${cand.length} -> ${best.length}`);
}

if (asJson) { console.log(JSON.stringify(best, null, 2)); process.exit(0); }

console.log(`# Поиск: «${query}»\n`);
best.forEach((r, n) => {
  console.log(`## ${n + 1}. ${(r.score * 100).toFixed(1)}%  —  ${r.file}, фрагмент ${r.chunk}\n`);
  console.log(r.text + '\n');
});
