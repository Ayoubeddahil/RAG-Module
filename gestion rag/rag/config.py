"""Configuration centrale du pipeline RAG.

Toutes les valeurs peuvent être surchargées par variables d'environnement,
ce qui permet de changer de modèle ou de paramètres sans modifier le code.
"""
import os

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _float(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


# --- Membre 1 : ingestion -------------------------------------------------
# Modèle d'embeddings (Hugging Face). "hash" = embedder de test sans modèle.
EMBEDDING_MODEL = os.environ.get("RAG_EMBEDDING_MODEL", "intfloat/multilingual-e5-base")
EMBEDDING_DEVICE = os.environ.get("RAG_EMBEDDING_DEVICE")  # None = auto (cuda si dispo)
EMBEDDING_BATCH_SIZE = _int("RAG_EMBEDDING_BATCH_SIZE", 32)

# Taille des chunks en caractères (~ 180-220 tokens pour e5, limite 512 tokens).
CHUNK_SIZE = _int("RAG_CHUNK_SIZE", 900)
CHUNK_OVERLAP = _int("RAG_CHUNK_OVERLAP", 150)
MIN_CHUNK_CHARS = _int("RAG_MIN_CHUNK_CHARS", 40)

# OCR : déclenché quand une page PDF contient moins de N caractères de texte.
OCR_ENABLED = os.environ.get("RAG_OCR_ENABLED", "1") != "0"
OCR_LANG = os.environ.get("RAG_OCR_LANG", "fra+eng")
OCR_MIN_CHARS = _int("RAG_OCR_MIN_CHARS", 25)
OCR_DPI = _int("RAG_OCR_DPI", 300)

# --- Membre 2 : recherche et LLM ------------------------------------------
CHROMA_DIR = os.environ.get("RAG_CHROMA_DIR", os.path.join(BASE_DIR, "instance", "chroma"))
CHROMA_COLLECTION = os.environ.get("RAG_CHROMA_COLLECTION", "documents")

TOP_K = _int("RAG_TOP_K", 5)
# Distance cosinus maximale (0 = identique, 2 = opposé). Au-delà, le passage
# est jugé non pertinent et n'est pas envoyé au LLM.
# e5 donne des similarités « tassées » (≈0.70 même sans rapport, ≈0.80+ si
# pertinent) : 0.25 ≈ similarité 0.75. À calibrer avec scripts/evaluate.py,
# qui affiche les distances des bons et des mauvais passages.
MAX_DISTANCE = _float("RAG_MAX_DISTANCE", 0.25)

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "mistral")
OLLAMA_TIMEOUT = _int("OLLAMA_TIMEOUT", 180)
LLM_TEMPERATURE = _float("RAG_LLM_TEMPERATURE", 0.1)
LLM_NUM_CTX = _int("RAG_LLM_NUM_CTX", 8192)

# Nombre de tours de conversation conservés pour les questions de suivi.
HISTORY_TURNS = _int("RAG_HISTORY_TURNS", 6)
# Reformuler la question de suivi en question autonome avant la recherche.
CONDENSE_QUESTION = os.environ.get("RAG_CONDENSE_QUESTION", "1") != "0"
