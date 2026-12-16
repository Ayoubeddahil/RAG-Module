"""Tests du Membre 2 : recherche ChromaDB, prompt, citations, refus, suivi."""
from rag import answer, prompts
from rag.llm import set_llm
from tests.conftest import FakeLLM


def test_search_finds_right_page(indexed_store):
    from rag.embeddings import get_embedder

    hits = indexed_store.search(get_embedder().embed_query("Où sont stockés les produits chimiques ?"), k=3)
    top = hits[0]["metadata"]
    assert top["doc_name"] == "guide_securite_laboratoire.pdf" and top["page"] == 2
    assert hits == sorted(hits, key=lambda h: h["distance"])


def test_answer_returns_text_and_cited_sources(indexed_store, fake_llm):
    res = answer("Où sont stockés les produits chimiques ?")
    assert res["found"] is True
    assert "[1]" in res["answer"]
    assert res["sources"][0]["document"] == "guide_securite_laboratoire.pdf"
    assert res["sources"][0]["page"] == 2
    assert {"ref", "doc_id", "score", "extrait"} <= set(res["sources"][0])


def test_prompt_contains_context_and_strict_rules(indexed_store, fake_llm):
    answer("Quel est le point de rassemblement en cas d'incendie ?")
    messages = fake_llm.calls[-1]
    assert messages[0]["role"] == "system"
    assert "UNIQUEMENT" in messages[0]["content"] and prompts.NOT_FOUND in messages[0]["content"]
    assert "Document : guide_securite_laboratoire.pdf — page 3" in messages[-1]["content"]


def test_only_cited_sources_are_returned_and_fake_refs_removed(indexed_store):
    set_llm(FakeLLM(reply="Le tri fusion est en O(n log n) [2]. Voir aussi [9]."))
    res = answer("complexité du tri fusion", top_k=3)
    assert [s["ref"] for s in res["sources"]] == [2]
    assert "[9]" not in res["answer"]


def test_out_of_corpus_question_is_refused_without_calling_llm(indexed_store, fake_llm):
    res = answer("Quelle est la capitale du Pérou ?", max_distance=0.7)
    assert res["found"] is False and res["sources"] == []
    assert res["answer"] == prompts.NOT_FOUND
    assert fake_llm.calls == []


def test_llm_refusal_is_detected(indexed_store):
    set_llm(FakeLLM(reply=prompts.NOT_FOUND))
    res = answer("Où sont stockés les produits chimiques ?")
    assert res["found"] is False and res["sources"] == []


def test_llm_unavailable_gives_extractive_fallback(indexed_store):
    set_llm(FakeLLM(fail=True))
    res = answer("Où sont stockés les produits chimiques ?")
    assert res["error"] and "indisponible" in res["answer"]
    assert res["sources"]   # les passages sont tout de même cités


def test_follow_up_question_uses_history(indexed_store, fake_llm):
    history = [
        {"role": "user", "content": "Quelle est la complexité du tri fusion ?"},
        {"role": "assistant", "content": "O(n log n) [1]."},
    ]
    res = answer("Et quel est son inconvénient ?", history)
    assert "tri fusion" in res["search_query"]
    assert res["sources"][0]["document"] == "cours_algorithmes.pptx"
    # l'historique est transmis au LLM, sans les anciens numéros de citation
    sent = fake_llm.calls[-1]
    assert sent[1] == {"role": "user", "content": "Quelle est la complexité du tri fusion ?"}
    assert "[1]" not in sent[2]["content"]


def test_doc_filter(indexed_store, fake_llm):
    res = answer("complexité du tri fusion", doc_ids=["cours_algorithmes.pptx"])
    assert {s["doc_id"] for s in res["sources"]} == {"cours_algorithmes.pptx"}


def test_delete_document_from_store(indexed_store):
    before = indexed_store.count()
    indexed_store.delete_document("cours_algorithmes.pptx")
    assert indexed_store.count() == before - 4
    assert "cours_algorithmes.pptx" not in indexed_store.document_ids()
