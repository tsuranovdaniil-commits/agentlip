"""
Извлечение текста из файлов ведомственных форматов.

Работает с байтами, а не с путями: документ может приходить с сетевой шары по
протоколу SMB и не иметь пути в локальной файловой системе.

Сканы без текстового слоя не выбрасываются, а помечаются как требующие OCR:
у платформы "Мост" есть эндпоинт /ocr, но его подключение — следующий этап,
и делать это вслепую, не зная доли таких файлов в корпусе, преждевременно.
"""
import csv
import io
import json


class NeedsOCR(Exception):
    """PDF без текстового слоя — распознавание пока не подключено."""


class Unsupported(Exception):
    """Формат не поддерживается модулем."""


def decode_text(data: bytes) -> str:
    # Ведомственные выгрузки нередко приходят в cp1251.
    for encoding in ("utf-8", "utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _extract_docx(data: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]

    # Таблицы в регламентах и сметах несут основную нагрузку — забираем их тоже.
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _extract_xlsx(data: bytes) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for sheet in wb.worksheets:
        parts.append(f"# Лист: {sheet.title}")
        for row in sheet.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if cells:
                parts.append(" | ".join(cells))
    wb.close()
    return "\n".join(parts)


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            pages.append("")
    text = "\n".join(pages).strip()

    # Пустой результат означает скан: текстового слоя нет, нужен OCR.
    if len(text) < 32:
        raise NeedsOCR(f"PDF без текстового слоя ({len(reader.pages)} стр.)")
    return text


def _extract_csv(data: bytes) -> str:
    raw = decode_text(data)
    try:
        dialect = csv.Sniffer().sniff(raw[:4096])
    except csv.Error:
        dialect = csv.excel
    rows = csv.reader(io.StringIO(raw), dialect)
    return "\n".join(" | ".join(c.strip() for c in row if c.strip()) for row in rows)


def _extract_json(data: bytes) -> str:
    raw = decode_text(data)
    try:
        return json.dumps(json.loads(raw), ensure_ascii=False, indent=1)
    except json.JSONDecodeError:
        return raw


_HANDLERS = {
    ".txt": decode_text,
    ".md": decode_text,
    ".csv": _extract_csv,
    ".json": _extract_json,
    ".docx": _extract_docx,
    ".xlsx": _extract_xlsx,
    ".pdf": _extract_pdf,
}


def extract(data: bytes, ext: str) -> str:
    handler = _HANDLERS.get((ext or "").lower())
    if handler is None:
        raise Unsupported(f"формат {ext or '(без расширения)'} не поддерживается")
    return handler(data)
