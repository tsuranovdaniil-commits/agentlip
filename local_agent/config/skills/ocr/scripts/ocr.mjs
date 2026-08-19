#!/usr/bin/env node
// OCR через Мост cifra48: изображение или PDF -> текст. Синхронно.
// Использование:
//   node ocr.mjs --file <путь> [--out текст.txt] [--pages]
// Ключ: env OPENCLAW_BRIDGE_API_KEY или --api-key. Зависимостей нет (Node 18+).

import { readFileSync, existsSync, statSync, writeFileSync } from 'node:fs';
import { basename, extname } from 'node:path';

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';
const OCR_URL = process.env.CIFRA_OCR_URL || 'https://bridge-back.admlr.lipetsk.ru/api/v1/ocr';

const MIME = {
  '.pdf':'application/pdf', '.png':'image/png', '.jpg':'image/jpeg',
  '.jpeg':'image/jpeg', '.heic':'image/heic', '.heif':'image/heif',
};

function arg(n, d) {
  const i = process.argv.indexOf('--' + n);
  if (i === -1) return d;
  const v = process.argv[i + 1];
  return (v === undefined || v.startsWith('--')) ? true : v;
}
const die = (m) => { console.error('ОШИБКА: ' + m); process.exit(1); };

const file = arg('file');
const apiKey = arg('api-key', process.env.OPENCLAW_BRIDGE_API_KEY);
const outFile = arg('out');
const showPages = arg('pages', false);

if (!file || file === true) die('нужен --file <путь к PDF или изображению>');
if (!existsSync(file)) die('файл не найден: ' + file);
if (!apiKey) die('нет ключа: задай OPENCLAW_BRIDGE_API_KEY или --api-key');

const ext = extname(file).toLowerCase();
if (!MIME[ext]) die(`формат ${ext} не поддерживается (нужно pdf/png/jpg/jpeg/heic/heif)`);

const size = statSync(file).size;
console.error(`[ocr] отправляю ${basename(file)} (${(size/1048576).toFixed(1)} МБ)...`);

const fd = new FormData();
fd.append('file', new Blob([readFileSync(file)], { type: MIME[ext] }), basename(file));

let res;
try {
  res = await fetch(OCR_URL, { method: 'POST', headers: { 'X-API-Key': apiKey, 'User-Agent': UA }, body: fd });
} catch (e) { die('сеть/Мост недоступен: ' + e.message); }

if (res.status !== 200) {
  const body = await res.text().catch(() => '');
  const hint = {
    400: 'файл не передан или повреждён',
    401: 'неверный API-ключ (OPENCLAW_BRIDGE_API_KEY)',
    403: 'заблокировано WAF — проблема с User-Agent',
    413: `файл слишком большой (${(size/1048576).toFixed(1)} МБ) — сожми или разбей по страницам`,
    415: 'неверный тип файла',
    500: 'внутренняя ошибка на стороне Моста, попробуй позже',
    502: 'прокси оборвал соединение — обычно слишком большой файл',
  }[res.status] || '';
  die(`Мост вернул HTTP ${res.status}${hint ? '. ' + hint : ''}. ${body.slice(0,200)}`);
}

const text = await res.text();
const pages = text.split(/^--- Страница \d+ ---$/m).filter(s => s.trim());
console.error(`[ocr] готово: ${text.length} символов${pages.length > 1 ? `, страниц: ${pages.length}` : ''}`);

if (!text.trim()) {
  console.error('[ocr] ВНИМАНИЕ: текст не распознан — возможно, изображение пустое или нечитаемое');
}

if (showPages) {
  // компактный обзор: сколько текста на каждой странице
  const marks = [...text.matchAll(/^--- Страница (\d+) ---$/gm)];
  marks.forEach((m, i) => {
    const start = m.index + m[0].length;
    const end = i + 1 < marks.length ? marks[i + 1].index : text.length;
    console.error(`  страница ${m[1]}: ${text.slice(start, end).trim().length} символов`);
  });
}

if (outFile && outFile !== true) {
  writeFileSync(String(outFile), text, 'utf8');
  console.error(`[ocr] сохранено: ${outFile}`);
  console.log(String(outFile));
} else {
  console.log(text);
}
