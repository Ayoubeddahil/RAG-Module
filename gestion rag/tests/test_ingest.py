"""Tests du Membre 1 : extraction, OCR, chunking, embeddings, ingest()."""
import pytest

from rag import chunking, config, extraction
from rag.ingest import ingest
from tests.conftest import tesseract_available


def test_pdf_extraction_keeps_page_numbers(demo_corpus):
    pages = extraction.extract(str(demo_corpus / "guide_securite_laboratoire.pdf"))
    assert [p["page"] for p in pages] == [1, 2, 3]
    assert "armoire ventilée" in pages[1]["text"]
    assert all(p["method"] == "text" for p in pages)


def test_pptx_extraction_reads_titles_tables_and_notes(demo_corpus):
    slides = extraction.extract(str(demo_corpus / "cours_algorithmes.pptx"))
    assert len(slides) == 4
    assert slides[1]["text"].startswith("Le tri fusion")
    assert "20 comparaisons" in slides[2]["text"]          # notes de la diapositive
    assert "Tri rapide | O(n log n)" in slides[3]["text"]    # tableau


@pytest.mark.skipif(not tesseract_available(), reason="Tesseract non installé")
def test_scanned_pdf_uses_ocr(demo_corpus):
    pages = extraction.extract(str(demo_corpus / "procedure_conges_scan.pdf"))
    assert pages[0]["method"] == "ocr"
    assert "15 jours" in pages[0]["text"]


def test_unsupported_format(tmp_path):
    f = tmp_path / "notes.docx"
    f.write_bytes(b"PK")
    with pytest.raises(ValueError):
        extraction.extract(str(f))


def test_clean_text_fixes_ligatures_and_hyphenation():
    assert extraction.clean_text("CondiƠons de la pro-\ncédure    ok") == "Conditions de la procédure ok"


def test_chunking_respects_size_and_overlap():
    para = " ".join(f"Phrase numéro {i} sur le sujet." for i in range(200))
    chunks = chunking.chunk_page(para, size=300, overlap=60)
    assert len(chunks) > 5
    assert all(len(c) <= 300 + 60 for c in chunks)
    # le début d'un chunk reprend la fin du précédent
    assert chunks[1].split()[0] in chunks[0]


def test_chunk_metadata(demo_corpus):
    pages = extraction.extract(str(demo_corpus / "guide_securite_laboratoire.pdf"))
    chunks = chunking.chunk_document(pages, "doc-1", "guide.pdf")
    meta = chunks[-1]["metadata"]
    assert set(meta) >= {"doc_id", "doc_name", "page", "chunk_in_page", "position"}
    assert meta["doc_name"] == "guide.pdf" and meta["page"] == 3
    assert [c["metadata"]["position"] for c in chunks] == list(range(len(chunks)))
    assert len({c["id"] for c in chunks}) == len(chunks)


def test_ingest_returns_chunks_with_normalized_embeddings(demo_corpus):
    chunks = ingest(str(demo_corpus / "cours_algorithmes.pptx"), doc_id="algo")
    assert len(chunks) == 4
    for c in chunks:
        assert len(c["embedding"]) > 0
        assert abs(sum(x * x for x in c["embedding"]) - 1) < 1e-6
        assert c["metadata"]["doc_name"] == "cours_algorithmes.pptx"


def test_ingest_missing_file():
    with pytest.raises(FileNotFoundError):
        ingest("/nexiste/pas.pdf")


def test_e5_prefixes_are_used(monkeypatch):
    """multilingual-e5 exige « passage: » et « query: »."""
    from rag import embeddings

    seen = []

    class FakeModel:
        def encode(self, texts, **kw):
            seen.extend(texts)
            import numpy as np
            return np.ones((len(texts), 3))

    emb = embeddings.E5Embedder.__new__(embeddings.E5Embedder)
    emb.model = FakeModel()
    emb.embed_passages(["texte"])
    emb.embed_query("question")
    assert seen == ["passage: texte", "query: question"]
    assert config.EMBEDDING_MODEL == "hash"  # les tests n'utilisent jamais le vrai modèle
