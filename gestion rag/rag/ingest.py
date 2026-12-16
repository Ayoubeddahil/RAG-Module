"""Livrable du Membre 1 : ingest(fichier) -> liste de chunks + embeddings."""
import os
import time
import uuid

from . import chunking, extraction
from .embeddings import get_embedder


def ingest(fichier: str, doc_id: str = None, doc_name: str = None):
    """Extrait, découpe et vectorise un document PDF ou PPTX.

    Args:
        fichier: chemin du fichier sur le disque.
        doc_id: identifiant du document (celui de la base SQLite). Généré si absent.
        doc_name: nom affiché dans les citations (par défaut, le nom du fichier).

    Returns:
        Liste de dicts :
        {
          "id": "<doc_id>:<page>:<n>",
          "text": "...",
          "embedding": [float, ...],
          "metadata": {"doc_id", "doc_name", "page", "chunk_in_page",
                       "position", "method", "n_chars"}
        }
    """
    if not os.path.isfile(fichier):
        raise FileNotFoundError(fichier)
    doc_id = doc_id or str(uuid.uuid4())
    doc_name = doc_name or os.path.basename(fichier)

    pages = extraction.extract(fichier)
    chunks = chunking.chunk_document(pages, doc_id, doc_name)
    if not chunks:
        return []

    vectors = get_embedder().embed_passages([c["text"] for c in chunks])
    for chunk, vec in zip(chunks, vectors):
        chunk["embedding"] = vec
    return chunks


def ingest_with_stats(fichier: str, doc_id: str = None, doc_name: str = None):
    """Variante qui renvoie aussi des statistiques (pour l'interface et le rapport)."""
    t0 = time.perf_counter()
    chunks = ingest(fichier, doc_id, doc_name)
    pages = {c["metadata"]["page"] for c in chunks}
    ocr_pages = {c["metadata"]["page"] for c in chunks if c["metadata"]["method"] == "ocr"}
    return chunks, {
        "chunks": len(chunks),
        "pages_with_text": len(pages),
        "ocr_pages": len(ocr_pages),
        "seconds": round(time.perf_counter() - t0, 2),
    }
