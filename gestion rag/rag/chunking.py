"""Découpage du texte en chunks avec métadonnées (Membre 1).

Stratégie : on découpe page par page (pour que chaque chunk ait une page
précise à citer), en respectant les paragraphes puis les phrases, avec un
chevauchement entre chunks consécutifs pour ne pas couper une idée en deux.
"""
import re

from . import config

_SENTENCE_RE = re.compile(r"(?<=[.!?;:])\s+(?=[A-ZÀ-ÖØ-Þ0-9«\"(])")


def _split_units(text: str):
    """Paragraphes, puis phrases pour les paragraphes trop longs, puis coupe brute."""
    units = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= config.CHUNK_SIZE:
            units.append(para)
            continue
        for sent in _SENTENCE_RE.split(para):
            sent = sent.strip()
            while len(sent) > config.CHUNK_SIZE:
                cut = sent.rfind(" ", 0, config.CHUNK_SIZE)
                cut = cut if cut > config.CHUNK_SIZE // 2 else config.CHUNK_SIZE
                units.append(sent[:cut].strip())
                sent = sent[cut:].strip()
            if sent:
                units.append(sent)
    return units


def _tail(text: str, size: int) -> str:
    """Fin du chunk précédent, coupée sur une frontière de mot, pour le chevauchement."""
    if size <= 0 or len(text) <= size:
        return text if size > 0 else ""
    tail = text[-size:]
    space = tail.find(" ")
    return tail[space + 1:] if 0 <= space < size // 2 else tail


def chunk_page(text: str, size=None, overlap=None):
    size = size or config.CHUNK_SIZE
    overlap = config.CHUNK_OVERLAP if overlap is None else overlap
    chunks, current = [], ""
    for unit in _split_units(text):
        candidate = f"{current}\n{unit}".strip() if current else unit
        if len(candidate) <= size:
            current = candidate
            continue
        if current:
            chunks.append(current)
            prefix = _tail(current, overlap)
            current = f"{prefix}\n{unit}".strip() if prefix and len(prefix) + len(unit) < size else unit
        else:
            current = unit
    if current:
        chunks.append(current)
    return chunks


def chunk_document(pages, doc_id: str, doc_name: str):
    """Renvoie une liste de dicts {id, text, metadata} pour tout le document."""
    out = []
    position = 0
    for page in pages:
        page_chunks = [c for c in chunk_page(page["text"]) if len(c) >= config.MIN_CHUNK_CHARS]
        for i, text in enumerate(page_chunks):
            out.append({
                "id": f"{doc_id}:{page['page']}:{i}",
                "text": text,
                "metadata": {
                    "doc_id": doc_id,
                    "doc_name": doc_name,
                    "page": int(page["page"]),
                    "chunk_in_page": i,          # position dans la page
                    "position": position,        # position globale dans le document
                    "method": page.get("method", "text"),
                    "n_chars": len(text),
                },
            })
            position += 1
    return out
