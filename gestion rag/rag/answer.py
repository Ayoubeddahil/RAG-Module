"""Livrable du Membre 2 : answer(question, historique) -> réponse + sources."""
import logging
import re
import time

from . import config, prompts
from .embeddings import get_embedder
from .llm import LLMError, get_llm
from .store import get_store

log = logging.getLogger(__name__)

_CITATION_RE = re.compile(r"\[(\d{1,2})\]")


def _clean_history(historique):
    """Garde les N derniers tours valides au format {role, content}."""
    turns = []
    for t in historique or []:
        role = t.get("role")
        content = str(t.get("content", "")).strip()
        if role in ("user", "assistant") and content:
            # On retire les références [n] de l'historique : leurs numéros ne
            # correspondent pas au contexte du nouveau tour.
            turns.append({"role": role, "content": _CITATION_RE.sub("", content)[:2000]})
    return turns[-2 * config.HISTORY_TURNS:]


def condense_question(question, history, llm=None, model=None):
    """Transforme « et en 2020 ? » en question autonome pour la recherche."""
    if not history or not config.CONDENSE_QUESTION:
        return question
    llm = llm or get_llm()
    prompt = prompts.CONDENSE_PROMPT.format(
        history=prompts.format_history(history[-4:]), question=question)
    try:
        rewritten = llm.chat([{"role": "user", "content": prompt}], model=model, temperature=0)
        rewritten = rewritten.strip().strip('"«» ').splitlines()[0] if rewritten.strip() else ""
        return rewritten if 5 <= len(rewritten) <= 500 else question
    except LLMError:
        # Repli : on concatène la dernière question utilisateur.
        last_user = next((t["content"] for t in reversed(history) if t["role"] == "user"), "")
        return f"{last_user} {question}".strip()


def _source(i, hit):
    m = hit["metadata"]
    excerpt = hit["text"].replace("\n", " ")
    return {
        "ref": i,
        "doc_id": m["doc_id"],
        "document": m["doc_name"],
        "page": m["page"],
        "score": round(1 - hit["distance"], 3),   # similarité cosinus
        "extrait": excerpt[:300] + ("…" if len(excerpt) > 300 else ""),
    }


def _extractive_fallback(hits):
    """Réponse sans LLM quand Ollama est indisponible : on montre les passages."""
    lines = ["⚠️ Le modèle de langage est indisponible. Voici les passages les plus pertinents :"]
    for i, h in enumerate(hits[:3], start=1):
        snippet = h["text"].replace("\n", " ")
        lines.append(f"[{i}] {snippet[:350]}{'…' if len(snippet) > 350 else ''}")
    return "\n\n".join(lines)


def answer(question: str, historique=None, *, doc_ids=None, top_k=None, model=None,
           max_distance=None):
    """Répond à une question à partir des documents indexés.

    Args:
        question: question de l'utilisateur.
        historique: liste [{"role": "user"|"assistant", "content": "..."}] des
            tours précédents (questions complémentaires).
        doc_ids: limite la recherche à certains documents (optionnel).
        top_k: nombre de passages à récupérer.
        model: modèle Ollama à utiliser (par défaut OLLAMA_MODEL).

    Returns:
        {
          "answer": str,
          "sources": [{"ref", "doc_id", "document", "page", "score", "extrait"}],
          "found": bool,                 # False si aucune information trouvée
          "search_query": str,           # question réellement utilisée pour la recherche
          "model": str,
          "timings": {"retrieval": s, "generation": s},
          "error": str | None
        }
    """
    question = (question or "").strip()
    if not question:
        raise ValueError("La question est vide.")
    history = _clean_history(historique)
    llm = get_llm()
    model = model or getattr(llm, "model", config.OLLAMA_MODEL)
    max_distance = config.MAX_DISTANCE if max_distance is None else max_distance
    result = {"answer": "", "sources": [], "found": False, "search_query": question,
              "model": model, "timings": {}, "error": None}

    # 1. Reformulation pour les questions de suivi
    t0 = time.perf_counter()
    search_query = condense_question(question, history, llm, model)
    result["search_query"] = search_query

    # 2. Recherche sémantique
    qvec = get_embedder().embed_query(search_query)
    hits = get_store().search(qvec, k=top_k or config.TOP_K, doc_ids=doc_ids)
    hits = [h for h in hits if h["distance"] <= max_distance]
    result["timings"]["retrieval"] = round(time.perf_counter() - t0, 3)

    if not hits:
        # Pas de contexte pertinent : on ne sollicite pas le LLM (zéro hallucination).
        result["answer"] = prompts.NOT_FOUND
        return result

    # 3. Génération
    t1 = time.perf_counter()
    try:
        text = llm.chat(prompts.build_messages(question, hits, history), model=model)
    except LLMError as exc:
        log.warning("LLM indisponible : %s", exc)
        result["error"] = str(exc)
        text = _extractive_fallback(hits)
    result["timings"]["generation"] = round(time.perf_counter() - t1, 3)

    # 4. Citations : on ne garde que les sources réellement citées.
    if prompts.NOT_FOUND.rstrip(".") in text:
        result["answer"] = prompts.NOT_FOUND
        return result

    cited = []
    for n in _CITATION_RE.findall(text):
        n = int(n)
        if 1 <= n <= len(hits) and n not in cited:
            cited.append(n)
    # Les numéros invalides (hallucinés) sont retirés du texte.
    text = _CITATION_RE.sub(lambda m: m.group(0) if 1 <= int(m.group(1)) <= len(hits) else "", text)

    refs = cited or list(range(1, len(hits) + 1))
    result["sources"] = [_source(n, hits[n - 1]) for n in refs]
    result["answer"] = text.strip()
    result["found"] = True
    return result
