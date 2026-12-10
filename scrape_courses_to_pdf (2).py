"""
Collect information about university subjects (matieres) from the web
and export it to a PDF: ONE PAGE PER SUBJECT.

Install:
    python -m pip install requests beautifulsoup4 reportlab

Run:
    python scrape_courses_to_pdf.py
"""

import re
import time
from html import escape
from urllib.parse import urlparse, parse_qs, unquote

import requests
from bs4 import BeautifulSoup
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, PageBreak, KeepInFrame, HRFlowable
)

# ---------------------------------------------------------------------------
# 1. Subjects. "query" = what we search for (more precise than the title).
#    "wiki" = Wikipedia article title to try first (optional but more reliable).
# ---------------------------------------------------------------------------
SUBJECTS = [
    {"name": "Optimisation combinatoire",
     "query": "Optimisation combinatoire", "wiki": "Optimisation combinatoire"},
    {"name": "Langue anglaise",
     "query": "Anglais technique pour ingénieurs informatique", "wiki": "Anglais"},
    {"name": "Réseaux émergents sans fil",
     "query": "Réseaux sans fil émergents 5G IoT", "wiki": "Réseau sans fil"},
    {"name": "Ingénierie logicielle",
     "query": "Génie logiciel cours", "wiki": "Génie logiciel"},
    {"name": "Statistiques et analyse des données",
     "query": "Analyse des données statistique cours", "wiki": "Analyse des données"},
    {"name": "Transition numérique vers l'IA",
     "query": "Intelligence artificielle transformation numérique",
     "wiki": "Intelligence artificielle"},
    {"name": "Théorie des langages et calculabilité",
     "query": "Théorie des langages formels calculabilité cours",
     "wiki": "Théorie de la calculabilité"},
]

HEADERS = {"User-Agent": "Mozilla/5.0 (course-info-scraper; educational use)"}
TIMEOUT = 15
MAX_CHARS = 3800          # amount of Wikipedia text per page
MAX_LINKS = 6             # web resources per page
SKIP_SECTIONS = {"voir aussi", "notes et références", "références", "liens externes",
                 "bibliographie", "articles connexes", "notes", "annexes",
                 "see also", "references", "external links", "notes and references",
                 "further reading"}


# ---------------------------------------------------------------------------
# 2. Scraping functions
# ---------------------------------------------------------------------------
def _wiki_api(lang, params):
    r = requests.get(f"https://{lang}.wikipedia.org/w/api.php", headers=HEADERS,
                     timeout=TIMEOUT, params={**params, "format": "json"})
    r.raise_for_status()
    return r.json()


def _parse_sections(text):
    """Split a Wikipedia plain-text extract into [(heading, [paragraphs])]."""
    sections, heading, paras = [], "Présentation", []
    for line in text.split("\n"):
        line = line.strip()
        m = re.match(r"^=+\s*(.+?)\s*=+$", line)
        if m:
            if paras:
                sections.append((heading, paras))
            heading, paras = m.group(1), []
        elif line:
            paras.append(line)
    if paras:
        sections.append((heading, paras))
    return sections


def get_wikipedia_content(title_guess, query, langs=("fr", "en")):
    """Return dict(title, url, sections) from Wikipedia, or None."""
    for lang in langs:
        try:
            title = title_guess
            data = _wiki_api(lang, {"action": "query", "prop": "extracts",
                                    "explaintext": 1, "redirects": 1, "titles": title})
            page = next(iter(data["query"]["pages"].values()))

            # Article not found -> fall back to search
            if "missing" in page or len(page.get("extract", "")) < 300:
                hits = _wiki_api(lang, {"action": "query", "list": "search",
                                        "srsearch": query, "srlimit": 1})["query"]["search"]
                if not hits:
                    continue
                title = hits[0]["title"]
                data = _wiki_api(lang, {"action": "query", "prop": "extracts",
                                        "explaintext": 1, "redirects": 1, "titles": title})
                page = next(iter(data["query"]["pages"].values()))

            text = page.get("extract", "")
            if len(text) < 300:
                continue

            # Keep useful sections until we reach the character budget
            kept, total = [], 0
            for heading, paras in _parse_sections(text):
                if heading.lower() in SKIP_SECTIONS:
                    continue
                section_paras = []
                for p in paras:
                    if total + len(p) > MAX_CHARS:
                        break
                    section_paras.append(p)
                    total += len(p)
                if section_paras:
                    kept.append((heading, section_paras))
                if total >= MAX_CHARS:
                    break

            real_title = page.get("title", title)
            return {"title": real_title, "lang": lang, "sections": kept,
                    "url": f"https://{lang}.wikipedia.org/wiki/{real_title.replace(' ', '_')}"}
        except (requests.RequestException, KeyError, ValueError, StopIteration) as e:
            print(f"  [wikipedia/{lang}] failed: {e}")
    return None


def search_web_resources(query, max_results=MAX_LINKS):
    """Scrape DuckDuckGo's HTML page: title, link and snippet of top results."""
    try:
        r = requests.post("https://html.duckduckgo.com/html/", data={"q": query},
                          headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
    except requests.RequestException as e:
        print(f"  [duckduckgo] failed for '{query}': {e}")
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    results = []
    for res in soup.select("div.result"):
        a = res.select_one("a.result__a")
        if not a:
            continue
        href = a.get("href", "")
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        snip = res.select_one(".result__snippet")
        results.append({"title": a.get_text(strip=True), "url": href,
                        "snippet": snip.get_text(" ", strip=True) if snip else ""})
        if len(results) >= max_results:
            break
    return results


# ---------------------------------------------------------------------------
# 3. PDF generation (one page per subject)
# ---------------------------------------------------------------------------
def build_pdf(data, path="matieres.pdf"):
    ss = getSampleStyleSheet()
    blue = colors.HexColor("#1a4f8b")
    title_style = ParagraphStyle("t", parent=ss["Title"], textColor=blue,
                                 fontSize=22, alignment=0, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=blue,
                        fontSize=13, spaceBefore=8, spaceAfter=3)
    body = ParagraphStyle("b", parent=ss["Normal"], fontSize=9.5, leading=13,
                          spaceAfter=4)
    small = ParagraphStyle("s", parent=body, fontSize=8.5, leading=11,
                           textColor=colors.HexColor("#444444"))
    link = ParagraphStyle("l", parent=body, fontSize=9, textColor=blue,
                          spaceAfter=0)

    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=2*cm, rightMargin=2*cm,
                            topMargin=1.8*cm, bottomMargin=1.8*cm,
                            title="Fiches des matières")
    frame_w, frame_h = A4[0] - 4*cm, A4[1] - 3.6*cm - 0.3*cm

    story = []
    for i, item in enumerate(data, 1):
        page = [Paragraph(f"{i}. {escape(item['name'])}", title_style),
                HRFlowable(width="100%", thickness=1.5, color=blue, spaceAfter=6)]

        wiki = item["wiki"]
        if wiki:
            for heading, paras in wiki["sections"]:
                page.append(Paragraph(escape(heading), h2))
                for p in paras:
                    page.append(Paragraph(escape(p), body))
            page.append(Paragraph(
                f'Source : Wikipédia ({wiki["lang"]}) - '
                f'<link href="{escape(wiki["url"])}" color="#1a4f8b">{escape(wiki["url"])}</link>',
                small))
        else:
            page.append(Paragraph("Aucune description trouvée.", body))

        page.append(Paragraph("Ressources en ligne", h2))
        if item["links"]:
            for l in item["links"]:
                page.append(Paragraph(
                    f'<link href="{escape(l["url"])}">{escape(l["title"])}</link>', link))
                if l["snippet"]:
                    page.append(Paragraph(escape(l["snippet"]), small))
        else:
            page.append(Paragraph("Aucune ressource trouvée.", body))

        # Guarantees exactly one page per subject (shrinks text slightly if needed)
        story.append(KeepInFrame(frame_w, frame_h, page, mode="shrink"))
        if i < len(data):
            story.append(PageBreak())

    doc.build(story)
    print(f"PDF saved: {path}")


# ---------------------------------------------------------------------------
# 4. Main
# ---------------------------------------------------------------------------
def main():
    data = []
    for s in SUBJECTS:
        print(f"Collecting: {s['name']}")
        data.append({
            "name": s["name"],
            "wiki": get_wikipedia_content(s["wiki"], s["query"]),
            "links": search_web_resources(s["query"]),
        })
        time.sleep(2)  # be polite to the servers
    build_pdf(data)


if __name__ == "__main__":
    main()
