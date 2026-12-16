"""Extraction du texte des documents PDF et PPTX (Membre 1).

Chaque document est transformé en une liste de « pages » :
    {"page": 1, "text": "...", "method": "text" | "ocr"}
Pour un PPTX, une diapositive = une page (le texte des notes est ajouté).
"""
import io
import logging
import os
import re
import unicodedata

from . import config

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".pptx"}

# Ligatures que certains PDF encodent dans la zone d'usage privé ou en glyphes uniques.
_LIGATURES = {
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl",
    "ﬅ": "st", "ﬆ": "st", "Ơ": "ti", "Œ": "OE", "œ": "oe",
}


def clean_text(text: str) -> str:
    """Normalise le texte extrait (ligatures, césures, espaces)."""
    if not text:
        return ""
    for src, dst in _LIGATURES.items():
        text = text.replace(src, dst)
    # Les « Ɵ »/« Ō » de certains générateurs PDF sont des ligatures « ti »/« ft ».
    text = text.replace("Ɵ", "ti").replace("Ō", "ft")
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("­", "")                     # trait d'union conditionnel
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)          # mot coupé en fin de ligne
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ----------------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------------
def _ocr_page(page) -> str:
    """OCR Tesseract d'une page PyMuPDF rendue en image."""
    try:
        import pytesseract
        from PIL import Image
    except ImportError:  # pragma: no cover - dépendance optionnelle
        log.warning("pytesseract/Pillow non installés : OCR ignoré.")
        return ""
    try:
        pix = page.get_pixmap(dpi=config.OCR_DPI)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        return pytesseract.image_to_string(img, lang=config.OCR_LANG)
    except Exception as exc:  # Tesseract absent, langue manquante...
        log.warning("OCR impossible sur la page %s : %s", page.number + 1, exc)
        return ""


def extract_pdf(path: str):
    import pymupdf  # PyMuPDF

    pages = []
    with pymupdf.open(path) as doc:
        for page in doc:
            # sort=True : ordre de lecture (haut→bas, gauche→droite)
            text = page.get_text("text", sort=True)
            method = "text"
            if config.OCR_ENABLED and len(text.strip()) < config.OCR_MIN_CHARS:
                ocr_text = _ocr_page(page)
                if len(ocr_text.strip()) > len(text.strip()):
                    text, method = ocr_text, "ocr"
            pages.append({"page": page.number + 1, "text": clean_text(text), "method": method})
    return pages


# ----------------------------------------------------------------------------
# PPTX
# ----------------------------------------------------------------------------
def _shape_texts(shape):
    """Parcourt récursivement une forme (groupes, tableaux, zones de texte)."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for sub in shape.shapes:
            yield from _shape_texts(sub)
        return
    if getattr(shape, "has_table", False) and shape.has_table:
        for row in shape.table.rows:
            cells = [c.text_frame.text.strip() for c in row.cells if c.text_frame.text.strip()]
            if cells:
                yield " | ".join(cells)
        return
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        txt = shape.text_frame.text.strip()
        if txt:
            yield txt


def extract_pptx(path: str):
    from pptx import Presentation

    prs = Presentation(path)
    pages = []
    for idx, slide in enumerate(prs.slides, start=1):
        # Titre en premier pour donner du contexte au chunk.
        title_shape = slide.shapes.title
        parts = []
        if title_shape is not None and title_shape.has_text_frame and title_shape.text_frame.text.strip():
            parts.append(title_shape.text_frame.text.strip())
        for shape in slide.shapes:
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            parts.extend(_shape_texts(shape))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append("Notes : " + notes)
        pages.append({"page": idx, "text": clean_text("\n".join(parts)), "method": "text"})
    return pages


def extract(path: str):
    """Point d'entrée : choisit l'extracteur selon l'extension."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return extract_pdf(path)
    if ext == ".pptx":
        return extract_pptx(path)
    raise ValueError(f"Format non pris en charge : {ext} (attendu : PDF ou PPTX)")
