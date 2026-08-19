#!/usr/bin/env node
// Транскрибация аудио через Мост cifra48 (async + webhook на n8n).
// Использование:
//   node transcribe.mjs --file <путь> [--speakers N] [--timeout 900] [--poll 6] [--json]
// Токен берётся из env OPENCLAW_BRIDGE_API_KEY (или --api-key).
// Требует Node 18+ (глобальные fetch/FormData/Blob). Зависимостей нет.

import { readFileSync, existsSync, statSync, unlinkSync } from 'node:fs';
import { basename, extname, join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { tmpdir } from 'node:os';
import { spawnSync } from 'node:child_process';

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';
const SUBMIT_URL   = process.env.CIFRA_TRANSCRIBE_URL   || 'https://bridge-back.admlr.lipetsk.ru/api/v1/transcription';
// Адреса своего приёмника вебхука — задай в окружении (см. README, шаг 4).
const CALLBACK_URL = process.env.CIFRA_CALLBACK_URL || '';
const RESULT_URL   = process.env.CIFRA_RESULT_URL   || '';
const MAX_BYTES = 500 * 1024 * 1024;

const MIME = { '.mp3':'audio/mpeg', '.m4a':'audio/mp4', '.ogg':'audio/ogg', '.wav':'audio/wav' };

function arg(name, def = undefined) {
  const i = process.argv.indexOf('--' + name);
  if (i === -1) return def;
  const v = process.argv[i + 1];
  return (v === undefined || v.startsWith('--')) ? true : v;
}
function die(msg) { console.error('ОШИБКА: ' + msg); process.exit(1); }
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

const file = arg('file');
const apiKey = arg('api-key', process.env.OPENCLAW_BRIDGE_API_KEY);
const speakers = arg('speakers');
const timeoutSec = parseInt(arg('timeout', '900'), 10);
const pollSec = parseInt(arg('poll', '6'), 10);
const asJson = arg('json', false);

if (!file || file === true) die('нужен --file <путь к аудио>');
if (!existsSync(file)) die('файл не найден: ' + file);
if (!apiKey) die('нет ключа: задай OPENCLAW_BRIDGE_API_KEY или --api-key');
if (!CALLBACK_URL || !RESULT_URL) {
  die('не задан приёмник вебхука. Сервис асинхронный: он присылает результат на твой адрес.\n' +
      '       Подними n8n-воркфлоу из n8n-transcription-webhook.json и задай:\n' +
      '         CIFRA_CALLBACK_URL=https://твой-n8n/webhook/transcription\n' +
      '         CIFRA_RESULT_URL=https://твой-n8n/webhook/transcription-result');
}
const ext = extname(file).toLowerCase();
if (!MIME[ext]) die('неподдерживаемый формат ' + ext + ' (нужно mp3/m4a/ogg/wav)');
const size = statSync(file).size;
if (size > MAX_BYTES) die('файл больше 500 МБ (' + Math.round(size/1048576) + ' МБ)');

// Большие файлы не доезжают: прокси перед Мостом рвёт долгую загрузку -> HTTP 502.
// Речь всё равно распознаётся из моно 16 кГц, поэтому жмём заранее (нужен ffmpeg).
const SOFT_LIMIT = parseInt(arg('soft-limit', '25'), 10) * 1024 * 1024;
let upload = file, uploadExt = ext, tmpFile = null;

if (size > SOFT_LIMIT && !arg('no-compress', false)) {
  const probe = spawnSync('ffmpeg', ['-version'], { encoding: 'utf8' });
  if (probe.error) {
    console.error(`[transcribe] ВНИМАНИЕ: файл ${(size/1048576).toFixed(1)} МБ, а ffmpeg не найден.`);
    console.error('[transcribe] Мост может ответить 502 (обрыв долгой загрузки). Поставь ffmpeg или сожми файл вручную.');
  } else {
    tmpFile = join(tmpdir(), `tr-${randomUUID()}.mp3`);
    console.error(`[transcribe] файл ${(size/1048576).toFixed(1)} МБ — жму в моно 16 кГц / 48 кбит/с...`);
    const r = spawnSync('ffmpeg', ['-y','-i',file,'-ac','1','-ar','16000','-b:a','48k','-vn',tmpFile], { encoding:'utf8' });
    if (r.status === 0 && existsSync(tmpFile)) {
      const ns = statSync(tmpFile).size;
      console.error(`[transcribe] сжато: ${(size/1048576).toFixed(1)} МБ -> ${(ns/1048576).toFixed(1)} МБ`);
      upload = tmpFile; uploadExt = '.mp3';
    } else {
      console.error('[transcribe] сжать не удалось, отправляю оригинал');
      tmpFile = null;
    }
  }
}

const uploadSize = statSync(upload).size;
const corr = randomUUID();
const cb = `${CALLBACK_URL}?corr=${corr}`;

const fd = new FormData();
fd.append('file', new Blob([readFileSync(upload)], { type: MIME[uploadExt] }), basename(upload));
fd.append('callback_url', cb);
fd.append('callback_api_key', apiKey);
if (speakers && speakers !== true) fd.append('speakers_count', String(speakers));

console.error(`[transcribe] отправляю ${basename(file)} (${(uploadSize/1048576).toFixed(1)} МБ), corr=${corr}`);

// Мост регулярно рвёт соединение и придерживает запросы (403) — повторяем с выдержкой
let submit;
for (let attempt = 1; ; attempt++) {
  try {
    submit = await fetch(SUBMIT_URL, { method: 'POST', headers: { 'X-API-Key': apiKey, 'User-Agent': UA }, body: fd });
  } catch (e) {
    if (attempt < 6) {
      console.error(`[transcribe] сеть не ответила (попытка ${attempt}), повтор через ${5 * attempt}с...`);
      await sleep(5000 * attempt);
      continue;
    }
    if (tmpFile) { try { unlinkSync(tmpFile); } catch {} }
    die('Мост недоступен при отправке: ' + (e.cause?.code || e.message) + '. Попробуй позже.');
  }
  if ((submit.status === 403 || submit.status === 429) && attempt < 6) {
    console.error(`[transcribe] WAF придержал запрос (HTTP ${submit.status}), жду ${5 * attempt}с...`);
    await sleep(5000 * attempt);
    continue;
  }
  break;
}

if (submit.status !== 202) {
  const t = await submit.text().catch(() => '');
  if (tmpFile) { try { unlinkSync(tmpFile); } catch {} }
  if (submit.status === 502) {
    die(`Мост вернул HTTP 502 (Bad Gateway). Обычно это обрыв слишком долгой загрузки на прокси, ` +
        `а не поломка сервиса. Файл при отправке весил ${(uploadSize/1048576).toFixed(1)} МБ — ` +
        `сожми сильнее (--soft-limit 15) или разбей запись на части.`);
  }
  die(`Мост вернул HTTP ${submit.status} при отправке. ${t.slice(0,300)}`);
}
if (tmpFile) { try { unlinkSync(tmpFile); } catch {} }
console.error('[transcribe] принято (202), жду результат по вебхуку...');

// Опрос забирателя n8n по corr
const deadline = Date.now() + timeoutSec * 1000;
let result = null;
while (Date.now() < deadline) {
  await sleep(pollSec * 1000);
  let r;
  try { r = await fetch(`${RESULT_URL}?corr=${corr}`, { headers: { 'User-Agent': UA } }); }
  catch { continue; }
  if (r.status === 404) continue;              // ещё не пришло
  let data; try { data = await r.json(); } catch { continue; }
  const status = data?.status ?? data?.result?.status;
  if (status === 'completed' || Array.isArray(data?.transcribation_text) || Array.isArray(data?.result?.transcribation_text)) {
    result = data.result ?? data;
    break;
  }
  if (status === 'error' || status === 'failed') die('Мост сообщил об ошибке транскрибации: ' + JSON.stringify(data));
}

if (!result) die(`результат не пришёл за ${timeoutSec} сек (corr=${corr}). Проверь n8n-приёмник и доступность callback_url из сети Моста.`);

const segments = result.transcribation_text || [];
if (asJson) { console.log(JSON.stringify(result, null, 2)); process.exit(0); }

// Человекочитаемый вывод
const lines = [];
lines.push(`# Транскрипция: ${basename(file)}`);
lines.push(`job_id: ${result.job_id ?? '-'} | сегментов: ${segments.length}`);
lines.push('');
for (const s of segments) {
  const who = s.speaker ? `${s.speaker}: ` : '';
  const ts = (s.time_start || s.time_end) ? `[${s.time_start ?? '?'} → ${s.time_end ?? '?'}] ` : '';
  lines.push(`${ts}${who}${s.text}`);
}
console.log(lines.join('\n'));
