"""Embeddings multilingues (Membre 1).

multilingual-e5-base exige des préfixes : « passage: » pour les documents
indexés et « query: » pour les questions. Les vecteurs sont normalisés pour
que la distance cosinus de ChromaDB soit cohérente.

RAG_EMBEDDING_MODEL=hash active un embedder déterministe sans modèle
(sac de mots haché) : utile pour les tests automatiques et la CI, mais à ne
pas utiliser pour une vraie démonstration.
"""
import hashlib
import logging
import math
import re
import threading

from . import config

log = logging.getLogger(__name__)


class E5Embedder:
    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer

        log.info("Chargement du modèle d'embeddings %s ...", model_name)
        self.model = SentenceTransformer(model_name, device=config.EMBEDDING_DEVICE)
        self.name = model_name
        self.dim = self.model.get_sentence_embedding_dimension()

    def _encode(self, texts):
        vecs = self.model.encode(
            texts, batch_size=config.EMBEDDING_BATCH_SIZE,
            normalize_embeddings=True, show_progress_bar=False,
        )
        return [v.tolist() for v in vecs]

    def embed_passages(self, texts):
        return self._encode([f"passage: {t}" for t in texts])

    def embed_query(self, text):
        return self._encode([f"query: {text}"])[0]


class HashEmbedder:
    """Embedder de secours, sans réseau ni GPU (tests uniquement)."""

    name = "hash"

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _vec(self, text):
        v = [0.0] * self.dim
        tokens = re.findall(r"\w+", text.lower())
        for tok in tokens:
            if len(tok) < 3:
                continue
            # tronquer à 6 lettres ≈ racinisation grossière (pluriels, conjugaisons)
            for key in {tok, tok[:6]}:
                h = int(hashlib.md5(key.encode()).hexdigest(), 16)
                v[h % self.dim] += 1.0 if (h >> 8) % 2 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_passages(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


_embedder = None
_lock = threading.Lock()


def get_embedder():
    """Singleton paresseux : le modèle (~1 Go) n'est chargé qu'une fois."""
    global _embedder
    with _lock:
        if _embedder is None:
            if config.EMBEDDING_MODEL == "hash":
                _embedder = HashEmbedder()
            else:
                _embedder = E5Embedder(config.EMBEDDING_MODEL)
        return _embedder


def set_embedder(embedder):
    """Permet aux tests d'injecter un embedder."""
    global _embedder
    with _lock:
        _embedder = embedder
