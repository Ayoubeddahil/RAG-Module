"""Configuration commune des tests.

Les tests n'ont besoin ni du modèle e5 (≈1 Go) ni d'Ollama : on utilise
l'embedder « hash » et un faux LLM déterministe. Ils vérifient la logique du
pipeline (extraction, chunking, stockage, citations, refus, API Flask), pas la
qualité des modèles, qui est mesurée par scripts/evaluate.py.
"""
import os
import re
import shutil
import sys

os.environ["RAG_EMBEDDING_MODEL"] = "hash"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest  # noqa: E402

from rag import config, prompts  # noqa: E402
from rag.embeddings import HashEmbedder, set_embedder  # noqa: E402
from rag.llm import LLMError, set_llm  # noqa: E402
from rag.store import VectorStore, set_store  # noqa: E402

# Avec l'embedder « hash », les distances sont plus grandes qu'avec e5.
config.MAX_DISTANCE = 0.75


class FakeLLM:
    """Faux Ollama : recopie la première phrase du premier extrait et cite [1]."""

    model = "fake"

    def __init__(self, reply=None, fail=False):
        self.reply = reply
        self.fail = fail
        self.calls = []

    def chat(self, messages, model=None, temperature=None):
        self.calls.append(messages)
        if self.fail:
            raise LLMError("Ollama injoignable (test)")
        last = messages[-1]["content"]
        if last.startswith("Voici une conversation"):
            # Reformulation : on ajoute le sujet de la dernière question utilisateur.
            hist = re.findall(r"Utilisateur : (.+)", last)
            question = re.search(r"Question de suivi : (.+)", last).group(1)
            return f"{question} ({hist[-1]})" if hist else question
        if self.reply is not None:
            return self.reply
        first = re.search(r"\[1\] Document : .+?\n(.+?)(?:\n|$)", last)
        return f"{first.group(1)} [1]" if first else prompts.NOT_FOUND

    def status(self):
        return {"available": True, "model": self.model, "model_ready": True, "models": ["fake"]}


@pytest.fixture(scope="session")
def demo_corpus(tmp_path_factory):
    from scripts.make_sample_corpus import main as make

    folder = tmp_path_factory.mktemp("corpus")
    make(str(folder))
    return folder


@pytest.fixture
def store(tmp_path):
    s = VectorStore(path=str(tmp_path / "chroma"), collection="test")
    set_store(s)
    set_embedder(HashEmbedder())
    yield s
    set_store(None)


@pytest.fixture
def fake_llm():
    llm = FakeLLM()
    set_llm(llm)
    yield llm
    set_llm(None)


@pytest.fixture
def indexed_store(store, demo_corpus):
    from rag import index_document

    for name in os.listdir(demo_corpus):
        index_document(str(demo_corpus / name), doc_id=name, doc_name=name)
    return store


def tesseract_available():
    return shutil.which("tesseract") is not None
