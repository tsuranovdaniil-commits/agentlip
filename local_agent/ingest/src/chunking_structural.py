"""
Структурная нарезка документов на фрагменты.

ВНИМАНИЕ: подключать ТОЛЬКО вместе с гибридным поиском (разреженный вектор + плотный,
слияние RRF). По замеру на реальном корпусе смена одной лишь нарезки при чисто векторном
поиске делает ХУЖЕ: MRR 0,69 против 0,79 у текущей. Со связкой — 0,89.
Подробности и цифры: docs/ЗАМЕР-нарезка-и-поиск.md.

Сигнатура совместима с текущей `ingest/src/chunking.py`, поэтому переключение —
одна строка импорта:

    from .chunking_structural import chunk
    chunks = chunk(text, config.CHUNK_CHARS, config.CHUNK_OVERLAP, doc_title=name)

Что делает иначе:

1. Заголовки markdown задают ПУТЬ фрагмента, и путь кладётся внутрь текста.
   Фрагмент «| Кнопка | Статья | ... |» сам по себе не говорит ни о чём;
   с путём «[Справочник → 2.1. Охотуправление]» он становится осмысленным
   и для эмбеддинга, и для модели, которая по нему отвечает.

2. Каждая строка таблицы — отдельный фрагмент вместе с шапкой таблицы.
   Разрез по длине рубит таблицу поперёк: строка с ответом оказывается
   в одном фрагменте, а шапка с названиями колонок — в другом, и обе бесполезны.

3. «Статья N» в тексте закона — такая же граница, как заголовок. Без этого
   правила текст регионального кодекса (133 КБ сплошным текстом без пустых
   строк) давал ОДИН фрагмент на весь документ.

Перекрытие (overlap) здесь не нужно и игнорируется: границы проходят по смыслу,
а не по счётчику символов, поэтому склеивать нечего. Параметр оставлен в
сигнатуре ради совместимости.

Проверено на 4 документах надзорного блока (справочник составов, региональный
КоАП, разбор отчётности, перечень запроса данных) и наборе из 15 вопросов
инспектора: механическая нарезка — 4 верных ответа из 15, структурная — 13.
"""
import re

_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
_HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
_ARTICLE = re.compile(r"^\s*(Статья\s+\d+(?:\.\d+)*)\.?\s*(.*)$")
_PARAGRAPH = re.compile(r"\n{2,}")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+")


def _split_long(paragraph: str, limit: int) -> list[str]:
    """Абзац длиннее лимита режем по предложениям."""
    if len(paragraph) <= limit:
        return [paragraph]
    out, buf = [], ""
    for s in _SENTENCE.split(paragraph):
        if len(buf) + len(s) + 1 > limit and buf:
            out.append(buf.strip())
            buf = s
        else:
            buf = f"{buf} {s}".strip() if buf else s
    if buf.strip():
        out.append(buf.strip())
    return out


def chunk_structured(text: str, chunk_chars: int = 1200) -> list[dict]:
    """Возвращает [{'path': 'Раздел → Подраздел', 'text': ..., 'table': bool}]."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    chunks: list[dict] = []
    path: list[str] = []
    buf: list[str] = []

    def path_str() -> str:
        return " → ".join(p for p in path if p)

    def flush():
        nonlocal buf
        body = "\n".join(buf).strip()
        buf = []
        if not body:
            return
        paras: list[str] = []
        for p in _PARAGRAPH.split(body):
            p = p.strip()
            if p:
                paras.extend(_split_long(p, chunk_chars))
        acc = ""
        for p in paras:
            if acc and len(acc) + len(p) + 2 > chunk_chars:
                chunks.append({"path": path_str(), "text": acc.strip(), "table": False})
                acc = p
            else:
                acc = f"{acc}\n\n{p}" if acc else p
        if acc.strip():
            chunks.append({"path": path_str(), "text": acc.strip(), "table": False})

    i = 0
    while i < len(lines):
        line = lines[i]

        # «Статья N» — граница раздела в тексте закона
        art = _ARTICLE.match(line)
        if art and not line.startswith("#"):
            flush()
            del path[1:]
            title = (art.group(1) + (". " + art.group(2) if art.group(2) else "")).strip()
            if len(path) < 2:
                path.extend([""] * (2 - len(path)))
            path[1] = title
            buf.append(line)
            i += 1
            continue

        h = _HEADING.match(line)
        if h:                                   # заголовок закрывает накопленное
            flush()
            level = len(h.group(1))
            del path[level - 1:]
            while len(path) < level:
                path.append("")
            path[level - 1] = re.sub(r"[*_`]", "", h.group(2)).strip()
            i += 1
            continue

        # начало таблицы: строка, следом разделитель
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if _TABLE_ROW.match(line) and _TABLE_ROW.match(nxt) and _TABLE_SEP.match(nxt):
            flush()
            header = line.strip()
            i += 2
            while i < len(lines) and _TABLE_ROW.match(lines[i]):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if any(cells):
                    # каждая строка таблицы — отдельный фрагмент вместе с шапкой
                    chunks.append({"path": path_str(),
                                   "text": header + "\n" + lines[i].strip(),
                                   "table": True})
                i += 1
            continue

        buf.append(line)
        i += 1

    flush()
    return chunks


def chunk(text: str, chunk_chars: int = 1200, overlap: int = 0,
          doc_title: str = "") -> list[str]:
    """Совместимая замена прежней chunk(): список готовых к векторизации строк.

    overlap игнорируется — см. пояснение в шапке модуля.
    """
    out = []
    for c in chunk_structured(text, chunk_chars):
        head = " → ".join(p for p in (doc_title, c["path"]) if p)
        out.append(f"[{head}]\n{c['text']}" if head else c["text"])
    return out


# Самопроверка: python chunking_structural.py <файл.md>
if __name__ == "__main__":
    import sys
    from pathlib import Path

    if len(sys.argv) < 2:
        print("укажи файл: python chunking_structural.py <файл.md>")
        raise SystemExit(1)
    p = Path(sys.argv[1])
    структурные = chunk_structured(p.read_text(encoding="utf-8"))
    таблиц = sum(1 for c in структурные if c["table"])
    длины = sorted(len(c["text"]) for c in структурные)
    print(f"{p.name}: {len(структурные)} фрагментов, из них строк таблиц {таблиц}")
    if длины:
        print(f"медиана фрагмента: {длины[len(длины) // 2]} знаков")
    for c in структурные[:3]:
        print("---")
        print(f"[{c['path']}]")
        print(c["text"][:200])
