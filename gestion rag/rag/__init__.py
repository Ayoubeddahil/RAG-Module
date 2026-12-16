"""Pipeline RAG : ingestion (Membre 1), recherche + LLM (Membre 2).

Interface publique utilisée par l'application Flask (Membre 3) :
    ingest(fichier)                  -> chunks + embeddings
    index_document(fichier, id, nom) -> indexe dans ChromaDB
    remove_document(id)              -> supprime de ChromaDB
    answer(question, historique)     -> réponse + sources
"""
from .answer import answer
from .ingest import ingest, ingest_with_stats
from .store import get_store


def index_document(fichier: str, doc_id: str, doc_name: str):
    """Ingestion + stockage. Remplace un éventuel index précédent du document."""
    chunks, stats = ingest_with_stats(fichier, doc_id, doc_name)
    store = get_store()
    store.delete_document(doc_id)
    store.add_chunks(chunks)
    return stats


def remove_document(doc_id: str):
    get_store().delete_document(doc_id)


__all__ = ["ingest", "ingest_with_stats", "answer", "index_document", "remove_document"]
