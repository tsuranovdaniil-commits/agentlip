"""
Разбиение текста на фрагменты для векторизации.

Режем по границам абзацев, а не по символам: разрыв посреди предложения портит
эмбеддинг фрагмента и ухудшает поиск. Перекрытие сохраняет контекст на стыке.
"""
import re

_PARAGRAPH = re.compile(r"\n\s*\n")


def _split_long(paragraph: str, limit: int) -> list[str]:
    """Абзац длиннее лимита режем по предложениям."""
    if len(paragraph) <= limit:
        return [paragraph]
    sentences = re.split(r"(?<=[.!?])\s+", paragraph)
    out, buf = [], ""
    for s in sentences:
        if len(s) > limit:
            if buf:
                out.append(buf)
                buf = ""
            for i in range(0, len(s), limit):
                out.append(s[i : i + limit])
            continue
        if len(buf) + len(s) + 1 > limit:
            out.append(buf)
            buf = s
        else:
            buf = f"{buf} {s}".strip()
    if buf:
        out.append(buf)
    return out


def chunk(text: str, chunk_chars: int, overlap: int) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []

    pieces: list[str] = []
    for para in _PARAGRAPH.split(text):
        para = para.strip()
        if para:
            pieces.extend(_split_long(para, chunk_chars))

    chunks: list[str] = []
    buf = ""
    for piece in pieces:
        if buf and len(buf) + len(piece) + 1 > chunk_chars:
            chunks.append(buf)
            # Хвост предыдущего фрагмента переносим в следующий.
            buf = (_tail(buf, overlap) + "\n" + piece).strip() if overlap > 0 else piece
        else:
            buf = f"{buf}\n{piece}".strip() if buf else piece
    if buf:
        chunks.append(buf)
    return chunks


def _tail(text: str, overlap: int) -> str:
    """Хвост длиной до overlap, обрезанный по границе слова.

    Срез по счётчику символов рвёт слово пополам: на корпусе надзорного блока так
    начинались 126 фрагментов из 147 («зоряет гнёзда» вместо «разоряет гнёзда»).
    Эмбеддинг обрубка — шум: место в контексте занимает, смысла не добавляет.
    """
    if len(text) <= overlap:
        return text
    tail = text[-overlap:]
    # если срез попал внутрь слова — отступаем вперёд до ближайшего пробела
    for i, ch in enumerate(tail):
        if ch.isspace():
            return tail[i + 1:].lstrip()
    return tail.lstrip()
