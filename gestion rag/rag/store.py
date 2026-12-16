"""Stockage vectoriel et recherche sémantique avec ChromaDB (Membre 2)."""
import threading

from . import config

_store = None
_lock = threading.Lock()


class VectorStore:
    def __init__(self, path: str = None, collection: str = None, client=None):
        import chromadb
        from chromadb.config import Settings

        self.client = client or chromadb.PersistentClient(
            path=path or config.CHROMA_DIR,
            settings=Settings(anonymized_telemetry=False),
        )
        # Les embeddings sont fournis par ingest() : pas de fonction d'embedding Chroma.
        self.col = self.client.get_or_create_collection(
            name=collection or config.CHROMA_COLLECTION,
            metadata={"hnsw:space": "cosine"},
            embedding_function=None,
        )

    # --- écriture ---------------------------------------------------------
    def add_chunks(self, chunks, batch_size: int = 500):
        """Ajoute (ou remplace) les chunks produits par ingest()."""
        for i in range(0, len(chunks), batch_size):
            batch = chunks[i:i + batch_size]
            self.col.upsert(
                ids=[c["id"] for c in batch],
                documents=[c["text"] for c in batch],
                embeddings=[c["embedding"] for c in batch],
                metadatas=[c["metadata"] for c in batch],
            )
        return len(chunks)

    def delete_document(self, doc_id: str):
        self.col.delete(where={"doc_id": doc_id})

    # --- lecture ----------------------------------------------------------
    def search(self, query_embedding, k: int = None, doc_ids=None):
        """Renvoie les k passages les plus proches, triés par distance croissante."""
        k = k or config.TOP_K
        total = self.col.count()
        if total == 0:
            return []
        where = None
        if doc_ids:
            doc_ids = list(doc_ids)
            where = {"doc_id": doc_ids[0]} if len(doc_ids) == 1 else {"doc_id": {"$in": doc_ids}}
        res = self.col.query(
            query_embeddings=[query_embedding],
            n_results=min(k, total),
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        hits = []
        for cid, text, meta, dist in zip(res["ids"][0], res["documents"][0],
                                         res["metadatas"][0], res["distances"][0]):
            hits.append({"id": cid, "text": text, "metadata": meta, "distance": float(dist)})
        return hits

    def count(self, doc_id: str = None) -> int:
        if doc_id is None:
            return self.col.count()
        return len(self.col.get(where={"doc_id": doc_id}, include=[])["ids"])

    def document_ids(self):
        metas = self.col.get(include=["metadatas"])["metadatas"]
        return sorted({m["doc_id"] for m in metas})


def get_store() -> VectorStore:
    global _store
    with _lock:
        if _store is None:
            _store = VectorStore()
        return _store


def set_store(store):
    """Injection pour les tests."""
    global _store
    with _lock:
        _store = store
