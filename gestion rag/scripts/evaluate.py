"""Évaluation de la qualité et de la fiabilité du RAG (Membre 3), et comparaison
des LLM (Membre 2).

Exemples :
  # Corpus de démo, index temporaire, recherche seule (sans Ollama)
  python scripts/evaluate.py --corpus corpus/demo --questions eval/questions_demo.json --retrieval-only

  # Comparaison Mistral / Qwen sur l'index de l'application
  python scripts/evaluate.py --questions eval/questions_corpus.json --models mistral,qwen2.5:7b

Sorties (dossier eval/resultats/<date>/) :
  - <modele>.csv : une ligne par question (+ colonne note_humaine à remplir)
  - resume.md    : tableau récapitulatif à coller dans le rapport
  - details.json : réponses complètes et sources

Métriques :
  doc@k / page@k   : le bon document / la bonne page figure parmi les k passages retrouvés
  rang             : position du premier passage correct (1 = idéal)
  dist_ok / dist_ko: distance du meilleur passage correct / du meilleur passage tout court
                     -> sert à calibrer RAG_MAX_DISTANCE
  mots_cles        : part des mots-clés attendus présents dans la réponse
  citation_ok      : au moins une source citée = bon document (et bonne page si connue)
  refus_correct    : questions hors corpus -> le système doit refuser
  faux_refus       : questions dans le corpus -> le système a refusé à tort
"""
import argparse
import csv
import json
import os
import statistics
import sys
import tempfile
import time
import unicodedata
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from rag import config, prompts  # noqa: E402
from rag.answer import answer, condense_question  # noqa: E402
from rag.embeddings import get_embedder  # noqa: E402
from rag.llm import LLMError, OllamaClient, set_llm  # noqa: E402
from rag.store import VectorStore, get_store, set_store  # noqa: E402


class NoLLM:
    """Remplace Ollama en mode --retrieval-only."""
    model = "aucun"

    def chat(self, *a, **k):
        raise LLMError("mode recherche seule")


def norm(s):
    s = unicodedata.normalize("NFKD", str(s).lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def build_temp_index(folder):
    from rag import index_document

    tmp = tempfile.mkdtemp(prefix="rag_eval_")
    set_store(VectorStore(path=tmp, collection="eval"))
    for name in sorted(os.listdir(folder)):
        if os.path.splitext(name)[1].lower() in (".pdf", ".pptx"):
            stats = index_document(os.path.join(folder, name), doc_id=name, doc_name=name)
            print(f"  indexé {name}: {stats}")


def is_correct(meta, q):
    if not q.get("expected_doc") or meta["doc_name"] != q["expected_doc"]:
        return False
    pages = q.get("expected_pages") or []
    return not pages or meta["page"] in pages


def retrieval_metrics(q, search_query, k):
    hits = get_store().search(get_embedder().embed_query(search_query), k=k)
    row = {"doc@k": None, "page@k": None, "rang": None, "dist_ok": None,
           "dist_ko": round(hits[0]["distance"], 3) if hits else None}
    if q.get("expect_refusal") or not q.get("expected_doc"):
        return row
    row["doc@k"] = int(any(h["metadata"]["doc_name"] == q["expected_doc"] for h in hits))
    row["page@k"] = int(any(is_correct(h["metadata"], q) for h in hits))
    for rank, h in enumerate(hits, start=1):
        if is_correct(h["metadata"], q):
            row["rang"], row["dist_ok"] = rank, round(h["distance"], 3)
            break
    return row


def answer_metrics(q, res):
    refused = not res["found"]
    row = {"refus": int(refused), "mots_cles": None, "citation_ok": None,
           "refus_correct": None, "faux_refus": None}
    if q.get("expect_refusal"):
        row["refus_correct"] = int(refused)
        return row
    row["faux_refus"] = int(refused)
    kws = q.get("expected_keywords") or []
    if kws:
        row["mots_cles"] = round(sum(norm(k) in norm(res["answer"]) for k in kws) / len(kws), 2)
    if q.get("expected_doc"):
        row["citation_ok"] = int(any(
            is_correct({"doc_name": s["document"], "page": s["page"]}, q) for s in res["sources"]))
    return row


def mean(values):
    vals = [v for v in values if v is not None]
    return round(statistics.mean(vals), 3) if vals else None


def summarize(rows):
    in_corpus = [r for r in rows if r["type"] != "hors_corpus"]
    out = [r for r in rows if r["type"] == "hors_corpus"]
    return {
        "questions": len(rows),
        "doc@k": mean([r["doc@k"] for r in in_corpus]),
        "page@k": mean([r["page@k"] for r in in_corpus]),
        "rang_moyen": mean([r["rang"] for r in in_corpus]),
        "dist_ok_moy": mean([r["dist_ok"] for r in in_corpus]),
        "dist_hors_corpus_moy": mean([r["dist_ko"] for r in out]),
        "mots_cles": mean([r.get("mots_cles") for r in in_corpus]),
        "citation_ok": mean([r.get("citation_ok") for r in in_corpus]),
        "refus_correct": mean([r.get("refus_correct") for r in out]),
        "faux_refus": mean([r.get("faux_refus") for r in in_corpus]),
        "latence_moy_s": mean([r.get("latence_s") for r in rows]),
    }


def run(questions, model, k, retrieval_only):
    rows, details = [], []
    for q in questions:
        history = q.get("history", [])
        t0 = time.perf_counter()
        if retrieval_only:
            search_query = condense_question(q["question"], history, NoLLM())
            res = None
        else:
            res = answer(q["question"], history, model=model, top_k=k)
            search_query = res["search_query"]
        latency = round(time.perf_counter() - t0, 2)

        row = {"id": q["id"], "type": q["type"], "question": q["question"],
               "requete_recherche": search_query, **retrieval_metrics(q, search_query, k)}
        if res is not None:
            row.update(answer_metrics(q, res))
            row["latence_s"] = latency
            row["reponse"] = res["answer"].replace("\n", " ")[:500]
            row["sources"] = "; ".join(f"{s['document']} p.{s['page']}" for s in res["sources"])
            row["erreur"] = res["error"] or ""
            row["note_humaine"] = ""   # 0 = faux/halluciné, 1 = partiel, 2 = correct et sourcé
            details.append({"id": q["id"], "question": q["question"], **res})
        rows.append(row)
        status = f"page@k={row['page@k']}" if row["page@k"] is not None else f"dist={row['dist_ko']}"
        print(f"  [{model}] {q['id']} {status}" + (f" refus={row.get('refus')}" if res else ""))
    return rows, details


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", default="eval/questions_demo.json")
    ap.add_argument("--corpus", help="dossier de PDF/PPTX à indexer dans un index temporaire")
    ap.add_argument("--models", default=config.OLLAMA_MODEL, help="ex. mistral,qwen2.5:7b")
    ap.add_argument("--k", type=int, default=config.TOP_K)
    ap.add_argument("--retrieval-only", action="store_true", help="n'appelle pas le LLM")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    with open(args.questions, encoding="utf-8") as fh:
        questions = json.load(fh)["questions"]
    if args.corpus:
        print(f"Indexation temporaire de {args.corpus} ...")
        build_temp_index(args.corpus)

    out_dir = args.out or os.path.join("eval", "resultats", datetime.now().strftime("%Y%m%d-%H%M"))
    os.makedirs(out_dir, exist_ok=True)

    models = ["recherche_seule"] if args.retrieval_only else [m.strip() for m in args.models.split(",") if m.strip()]
    summaries, all_details = {}, {}
    for model in models:
        if args.retrieval_only:
            set_llm(NoLLM())
        else:
            set_llm(OllamaClient(model=model))
        rows, details = run(questions, model, args.k, args.retrieval_only)
        summaries[model] = summarize(rows)
        all_details[model] = details
        safe = model.replace(":", "_").replace("/", "_")
        with open(os.path.join(out_dir, f"{safe}.csv"), "w", newline="", encoding="utf-8-sig") as fh:
            fields = list(dict.fromkeys(k for r in rows for k in r))
            writer = csv.DictWriter(fh, fieldnames=fields, delimiter=";")
            writer.writeheader()
            writer.writerows(rows)

    keys = list(next(iter(summaries.values())).keys())
    lines = [f"# Résultats d'évaluation — {datetime.now():%d/%m/%Y %H:%M}", "",
             f"Questions : `{args.questions}` · k = {args.k} · seuil de distance = {config.MAX_DISTANCE} · "
             f"embeddings = `{config.EMBEDDING_MODEL}`", "",
             "| Métrique | " + " | ".join(summaries) + " |", "|---|" + "---|" * len(summaries)]
    for key in keys:
        lines.append(f"| {key} | " + " | ".join("—" if s[key] is None else str(s[key]) for s in summaries.values()) + " |")
    lines += ["", "Calibrage du seuil : `dist_ok_moy` doit rester sous `RAG_MAX_DISTANCE`, "
              "et `dist_hors_corpus_moy` au-dessus. Choisissez un seuil entre les deux.",
              f"Phrase de refus attendue : « {prompts.NOT_FOUND} »"]
    with open(os.path.join(out_dir, "resume.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(out_dir, "details.json"), "w", encoding="utf-8") as fh:
        json.dump(all_details, fh, ensure_ascii=False, indent=2)
    print("\n".join(lines))
    print(f"\nRésultats écrits dans {out_dir}")


if __name__ == "__main__":
    main()
