"""Télécharge le corpus de démonstration listé dans corpus/sources.csv (Membre 1).

Formats d'URL acceptés dans la colonne « url » :
  - lien direct vers un .pdf / .pptx
  - page de ressource MIT OCW (…/resources/lec1/) : le lien PDF est extrait de la page
  - openstax:<slug> : l'URL du PDF est demandée à l'API de contenu d'OpenStax

Les manuels OpenStax complets font plusieurs centaines de pages : pour une
démo rapide, gardez-en un ou deux, ou découpez-les avec --max-pages.

Usage :
  python scripts/download_corpus.py                 # -> corpus/raw/
  python scripts/download_corpus.py --max-pages 80  # tronque les gros PDF
"""
import argparse
import csv
import os
import re
import sys
from urllib.parse import urljoin

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "Mozilla/5.0 (projet etudiant RAG; corpus de demonstration)"}
OPENSTAX_API = ("https://openstax.org/apps/cms/api/v2/pages/?type=books.Book"
                "&fields=title,high_resolution_pdf_url,low_resolution_pdf_url&slug={slug}")


def resolve(url):
    if url.startswith("openstax:"):
        slug = url.split(":", 1)[1]
        r = requests.get(OPENSTAX_API.format(slug=slug), headers=UA, timeout=30)
        r.raise_for_status()
        items = r.json().get("items", [])
        if not items:
            raise RuntimeError(f"livre OpenStax « {slug} » introuvable")
        pdf = items[0].get("low_resolution_pdf_url") or items[0].get("high_resolution_pdf_url")
        if not pdf:
            raise RuntimeError("pas de PDF annoncé par l'API ; téléchargez-le depuis "
                               f"https://openstax.org/details/books/{slug}")
        return pdf
    if re.search(r"\.(pdf|pptx)(\?|$)", url, re.I):
        return url
    # Page HTML (MIT OCW) : premier lien .pdf de la page.
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    links = re.findall(r'href="([^"]+\.pdf)"', r.text, re.I)
    if not links:
        raise RuntimeError("aucun lien PDF trouvé sur la page")
    return urljoin(url, links[0])


def truncate_pdf(path, max_pages):
    import pymupdf

    with pymupdf.open(path) as doc:
        if doc.page_count <= max_pages:
            return False
        doc.select(range(max_pages))
        doc.save(path + ".tmp", garbage=3, deflate=True)
    os.replace(path + ".tmp", path)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default=os.path.join(HERE, "..", "corpus", "sources.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "..", "corpus", "raw"))
    ap.add_argument("--max-pages", type=int, default=0, help="tronque les PDF plus longs (0 = non)")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    ok = failed = 0
    with open(args.sources, encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter=";"):
            dest = os.path.join(args.out, row["fichier"])
            if os.path.exists(dest):
                print(f"= déjà présent : {row['fichier']}")
                ok += 1
                continue
            try:
                url = resolve(row["url"].strip())
                print(f"↓ {row['fichier']}  <-  {url}")
                with requests.get(url, headers=UA, timeout=120, stream=True) as r:
                    r.raise_for_status()
                    with open(dest + ".part", "wb") as out:
                        for block in r.iter_content(1 << 16):
                            out.write(block)
                with open(dest + ".part", "rb") as fh_check:
                    head = fh_check.read(4)
                if head not in (b"%PDF", b"PK\x03\x04"):
                    os.remove(dest + ".part")
                    raise RuntimeError("le contenu téléchargé n'est pas un PDF/PPTX")
                os.replace(dest + ".part", dest)
                if args.max_pages and dest.lower().endswith(".pdf") and truncate_pdf(dest, args.max_pages):
                    print(f"  tronqué à {args.max_pages} pages")
                ok += 1
            except Exception as exc:
                print(f"✗ {row['fichier']} : {exc}", file=sys.stderr)
                failed += 1
    print(f"\n{ok} fichier(s) prêts, {failed} échec(s). Dossier : {os.path.abspath(args.out)}")
    print("Licences : voir corpus/sources.csv (à citer dans le rapport).")


if __name__ == "__main__":
    main()
