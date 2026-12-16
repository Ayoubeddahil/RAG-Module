"""
Collecte des informations sur les matières depuis le web et les exporte dans
un PDF : UNE PAGE PAR MATIÈRE. Le PDF peut ensuite être indexé par l'assistant
RAG, qui citera « matieres.pdf, page N » (page N = matière N).

Sources :
  - Wikipédia (fr, puis en) : texte de présentation de la matière ;
  - DuckDuckGo (HTML) : liens de ressources en ligne. DuckDuckGo bloque souvent
    les scripts ; dans ce cas, on prend les liens externes de l'article Wikipédia.

Installation (déjà incluse dans requirements.txt) :
    python -m pip install requests beautifulsoup4 reportlab

Utilisation, depuis le dossier du projet :
    python scripts/scrape_courses_to_pdf.py                 # -> corpus/matieres/matieres.pdf
    python scripts/scrape_courses_to_pdf.py --import        # + import et indexation dans l'application
    python scripts/scrape_courses_to_pdf.py --out mon.pdf   # autre fichier de sortie
"""

import argparse
import os
import re
import sys
import time
import unicodedata
from datetime import date
from html import escape
from urllib.parse import parse_qs, unquote, urlparse

import requests
from bs4 import BeautifulSoup
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, KeepInFrame, PageBreak, Paragraph, SimpleDocTemplate

PROJECT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_OUT = os.path.join(PROJECT_DIR, "corpus", "matieres", "matieres.pdf")

# ---------------------------------------------------------------------------
# 1. Matières.
#    "wiki"  = titre(s) d'article Wikipédia à essayer en premier. Une liste
#              combine plusieurs articles sur la même page (matière double).
#    "query" = recherche de secours, et requête pour les ressources en ligne.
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
     "wiki": ["Langage formel", "Calculabilité"]},
]

# Wikipédia demande un User-Agent qui identifie le programme et un contact :
# un User-Agent générique peut être limité ou refusé (pages vides).
HEADERS = {"User-Agent": "FSR-RAG-CourseScraper/1.1 (projet etudiant; contact: votre.email@exemple.com) "
                         "python-requests"}
TIMEOUT = 15
MAX_CHARS = 3800          # texte Wikipédia par page
MAX_LINKS = 6             # ressources en ligne par page
SKIP_SECTIONS = {"voir aussi", "notes et références", "références", "liens externes",
                 "bibliographie", "articles connexes", "notes", "annexes",
                 "see also", "references", "external links", "notes and references",
                 "further reading"}
# Domaines inutiles dans les liens externes (archives, catalogues, identifiants).
SKIP_LINK_DOMAINS = ("wikipedia.org", "wikimedia.org", "wikidata.org", "archive.org", "worldcat.org",
                     "doi.org", "books.google", "openlibrary.org", "bnf.fr", "idref.fr", "isni.org",
                     "viaf.org", "loc.gov", "persee.fr/authority", "universalis.fr")

session = requests.Session()
session.headers.update(HEADERS)


# ---------------------------------------------------------------------------
# 2. Requêtes HTTP avec nouvelles tentatives
# ---------------------------------------------------------------------------
def _request(method, url, retries=3, **kwargs):
    """GET/POST avec nouvel essai si le serveur demande de ralentir (429, 503)."""
    for attempt in range(retries):
        r = session.request(method, url, timeout=TIMEOUT, **kwargs)
        if r.status_code in (429, 503) and attempt < retries - 1:
            wait = int(r.headers.get("Retry-After", "0") or 0) or 2 ** (attempt + 1)
            print(f"  serveur occupé ({r.status_code}), nouvel essai dans {wait} s")
            time.sleep(wait)
            continue
        r.raise_for_status()
        return r
    return r


def _wiki_api(lang, params):
    r = _request("get", f"https://{lang}.wikipedia.org/w/api.php",
                 params={**params, "format": "json", "formatversion": 2})
    return r.json()


# ---------------------------------------------------------------------------
# 3. Wikipédia
# ---------------------------------------------------------------------------
def _parse_sections(text):
    """Découpe un extrait texte Wikipédia en [(titre, [paragraphes])]."""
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


def _cut_at_sentence(text, limit):
    """Coupe un paragraphe trop long à la dernière phrase complète avant la limite."""
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind(" ; "))
    return cut[:end + 1].strip() if end > limit // 3 else ""


def select_sections(text, budget):
    """Garde les sections utiles dans la limite de caractères, sans couper au milieu
    d'une liste : un paragraphe qui annonce une liste (« … : ») sans sa suite est retiré."""
    kept, total = [], 0
    for heading, paras in _parse_sections(text):
        if heading.lower() in SKIP_SECTIONS:
            continue
        chosen, full = [], False
        for p in paras:
            if total + len(p) > budget:
                rest = budget - total
                part = _cut_at_sentence(p, rest) if rest > 250 else ""
                if part:
                    chosen.append(part)
                    total += len(part)
                full = True
                break
            chosen.append(p)
            total += len(p)
        while chosen and chosen[-1].rstrip().endswith(":"):
            chosen.pop()
        if chosen:
            kept.append((heading, chosen))
        if full:
            break
    return kept


def _fetch_extract(lang, title):
    data = _wiki_api(lang, {"action": "query", "prop": "extracts", "explaintext": 1,
                            "redirects": 1, "titles": title})
    page = data["query"]["pages"][0]
    if page.get("missing") or len(page.get("extract", "")) < 300:
        return None
    return page["title"], page["extract"]


def _search_title(lang, query):
    hits = _wiki_api(lang, {"action": "query", "list": "search", "srsearch": query,
                            "srlimit": 1})["query"]["search"]
    return hits[0]["title"] if hits else None


def find_article(lang, title, fallback_queries):
    """Titre exact, sinon première réponse de la recherche Wikipédia."""
    found = _fetch_extract(lang, title)
    if found:
        return found
    for q in [title, *fallback_queries]:
        hit = _search_title(lang, q)
        if hit:
            found = _fetch_extract(lang, hit)
            if found:
                return found
    return None


def get_wikipedia_content(subject, langs=("fr", "en")):
    """Renvoie {"lang", "articles": [{"title", "url"}], "sections"} ou None."""
    titles = subject["wiki"] if isinstance(subject["wiki"], list) else [subject["wiki"]]
    for lang in langs:
        try:
            articles = []
            for title in titles:
                found = find_article(lang, title, [subject["name"], subject["query"]])
                if found and found[0] not in {a[0] for a in articles}:
                    articles.append(found)
            if not articles:
                continue
            budget = MAX_CHARS // len(articles)
            sections = []
            for real_title, text in articles:
                for heading, paras in select_sections(text, budget):
                    # Avec plusieurs articles, on précise lequel dans le titre de section.
                    label = f"{real_title} — {heading}" if len(articles) > 1 else heading
                    sections.append((label, paras))
            return {"lang": lang, "sections": sections,
                    "articles": [{"title": t, "url": f"https://{lang}.wikipedia.org/wiki/{t.replace(' ', '_')}"}
                                 for t, _ in articles]}
        except (requests.RequestException, KeyError, ValueError, IndexError) as e:
            print(f"  [wikipedia/{lang}] échec : {e}")
    return None


# ---------------------------------------------------------------------------
# 4. Ressources en ligne
# ---------------------------------------------------------------------------
def search_web_resources(query, max_results=MAX_LINKS):
    """Titre, lien et extrait des premiers résultats de la page HTML de DuckDuckGo."""
    try:
        r = _request("post", "https://html.duckduckgo.com/html/", data={"q": query}, retries=1)
    except requests.RequestException as e:
        print(f"  [duckduckgo] échec : {e}")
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
        if href.startswith("//"):
            href = "https:" + href
        if not href.startswith("http") or "duckduckgo.com/y.js" in href:   # publicités
            continue
        snip = res.select_one(".result__snippet")
        results.append({"title": a.get_text(strip=True), "url": href,
                        "snippet": snip.get_text(" ", strip=True) if snip else ""})
        if len(results) >= max_results:
            break
    if not results:
        # Code 202 / page « anomaly » : DuckDuckGo a détecté un script et renvoie un captcha.
        blocked = r.status_code == 202 or "anomaly" in r.text.lower()
        print("  [duckduckgo] " + ("bloqué (vérification anti-robot)" if blocked else "aucun résultat"))
    return results


def wikipedia_external_links(wiki, max_results=MAX_LINKS):
    """Repli : liens externes des articles Wikipédia (sites officiels, cours, normes...)."""
    if not wiki:
        return []
    links, domains = [], set()
    for art in wiki["articles"]:
        try:
            data = _wiki_api(wiki["lang"], {"action": "query", "prop": "extlinks", "titles": art["title"],
                                            "ellimit": 100, "redirects": 1})
        except (requests.RequestException, ValueError) as e:
            print(f"  [wikipedia/liens] échec : {e}")
            continue
        for item in data["query"]["pages"][0].get("extlinks", []):
            url = item.get("url", "")
            if url.startswith("//"):
                url = "https:" + url
            host = urlparse(url).netloc.lower().removeprefix("www.")
            if not url.startswith("http") or not host or any(d in url for d in SKIP_LINK_DOMAINS):
                continue
            if host in domains:          # un seul lien par site, pour varier les sources
                continue
            domains.add(host)
            path = unquote(urlparse(url).path).strip("/")
            title = host + (f" — {path[:60]}" if path else "")
            links.append({"title": title, "url": url,
                          "snippet": f"Lien cité dans l'article Wikipédia « {art['title']} »."})
            if len(links) >= max_results:
                return links
    return links


# ---------------------------------------------------------------------------
# 5. Police : les polices de base de ReportLab (Helvetica) n'ont ni ℝ, ni ℤ,
#    ni les symboles mathématiques ou phonétiques : ils s'affichaient en ■.
#    On cherche une police TrueType plus complète, et on remplace les
#    caractères qu'elle n'a pas.
# ---------------------------------------------------------------------------
FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/usr/share/fonts/TTF",
             "/Library/Fonts", "/System/Library/Fonts/Supplemental", os.path.expanduser("~/Library/Fonts"),
             os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
             os.path.expanduser(r"~\AppData\Local\Microsoft\Windows\Fonts")]
FONT_FILES = [("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),     # Linux, ou installée à la main
              ("segoeui.ttf", "segoeuib.ttf"),               # Windows
              ("Arial Unicode.ttf", "Arial Unicode.ttf"),    # macOS
              ("arial.ttf", "arialbd.ttf")]                  # Windows (moins complète)
REPLACEMENTS = {"ℝ": "R", "ℕ": "N", "ℤ": "Z", "ℚ": "Q", "ℂ": "C", "≈": "~", "≤": "<=", "≥": ">=",
                "≠": "!=", "→": "->", "←": "<-", "⇒": "=>", "×": "x", "−": "-", "∈": " dans ",
                "⊆": " inclus dans ", "⊂": " inclus dans ", "∑": "somme", "∞": "infini"}


def setup_font():
    """Renvoie (police normale, police grasse, ensemble des caractères disponibles)."""
    dirs = list(FONT_DIRS)
    try:  # matplotlib, s'il est installé, embarque DejaVu Sans
        import matplotlib
        dirs.insert(0, os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf"))
    except ImportError:
        pass
    for regular, bold in FONT_FILES:
        for d in dirs:
            path = os.path.join(d, regular)
            if os.path.isfile(path):
                bold_path = os.path.join(d, bold)
                try:
                    pdfmetrics.registerFont(TTFont("Corps", path))
                    pdfmetrics.registerFont(TTFont("Corps-Gras", bold_path if os.path.isfile(bold_path) else path))
                except Exception as e:  # fichier corrompu ou format non pris en charge
                    print(f"  police {path} ignorée : {e}")
                    continue
                chars = set(pdfmetrics.getFont("Corps").face.charToGlyph)
                print(f"Police : {path}")
                return "Corps", "Corps-Gras", chars
    print("Police : Helvetica (aucune police TrueType trouvée, certains symboles seront remplacés)")
    chars = set()
    for cp in range(0x20, 0x2200):          # caractères que Helvetica (WinAnsi/cp1252) sait afficher
        try:
            chr(cp).encode("cp1252")
            chars.add(cp)
        except UnicodeEncodeError:
            pass
    return "Helvetica", "Helvetica-Bold", chars


def make_safe(chars):
    def safe(text, clean=True):
        out = []
        for ch in text:
            if ord(ch) in chars or ch in "\n\t":
                out.append(ch)
            elif ch in REPLACEMENTS:
                out.append(REPLACEMENTS[ch])
            else:  # lettre accentuée rare -> lettre de base ; sinon le caractère est retiré
                base = unicodedata.normalize("NFKD", ch)
                out.append("".join(c for c in base if ord(c) in chars and not unicodedata.combining(c)))
        text = "".join(out)
        if clean:  # restes de transcription phonétique vidée : « () » ou « / / »
            text = re.sub(r"\(\s*\)|(?<![:/])/\s*/(?!/)", "", text)
        return escape(text)
    return safe


# ---------------------------------------------------------------------------
# 6. Génération du PDF (une page par matière)
# ---------------------------------------------------------------------------
def build_pdf(data, path=DEFAULT_OUT):
    font, font_bold, chars = setup_font()
    safe = make_safe(chars)
    ss = getSampleStyleSheet()
    blue = colors.HexColor("#1a4f8b")
    title_style = ParagraphStyle("t", parent=ss["Title"], fontName=font_bold, textColor=blue,
                                 fontSize=22, leading=26, alignment=0, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName=font_bold, textColor=blue,
                        fontSize=13, spaceBefore=8, spaceAfter=3)
    body = ParagraphStyle("b", parent=ss["Normal"], fontName=font, fontSize=9.5, leading=13, spaceAfter=4)
    small = ParagraphStyle("s", parent=body, fontSize=8.5, leading=11, textColor=colors.HexColor("#444444"))
    link = ParagraphStyle("l", parent=body, fontSize=9, textColor=blue, spaceAfter=0)

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                            topMargin=1.8 * cm, bottomMargin=1.8 * cm,
                            title="Fiches des matières", author="scrape_courses_to_pdf.py")
    frame_w, frame_h = A4[0] - 4 * cm, A4[1] - 3.6 * cm - 0.3 * cm

    story = []
    for i, item in enumerate(data, 1):
        page = [Paragraph(f"{i}. {safe(item['name'])}", title_style),
                HRFlowable(width="100%", thickness=1.5, color=blue, spaceAfter=6)]

        wiki = item["wiki"]
        if wiki:
            for heading, paras in wiki["sections"]:
                page.append(Paragraph(safe(heading), h2))
                for p in paras:
                    page.append(Paragraph(safe(p), body))
            sources = " ; ".join(f'<link href="{escape(a["url"])}" color="#1a4f8b">{safe(a["url"], clean=False)}</link>'
                                 for a in wiki["articles"])
            page.append(Paragraph(f'Source : Wikipédia ({wiki["lang"]}), consulté le '
                                  f'{date.today():%d/%m/%Y} - {sources}', small))
        else:
            page.append(Paragraph("Aucune description trouvée. Vérifiez le titre « wiki » de cette "
                                  "matière dans SUBJECTS.", body))

        page.append(Paragraph("Ressources en ligne", h2))
        if item["links"]:
            for res in item["links"]:
                page.append(Paragraph(f'<link href="{escape(res["url"])}">{safe(res["title"])}</link>', link))
                if res["snippet"]:
                    page.append(Paragraph(safe(res["snippet"]), small))
        else:
            page.append(Paragraph("Aucune ressource trouvée.", body))

        # Garantit exactement une page par matière (réduit légèrement le texte si besoin).
        story.append(KeepInFrame(frame_w, frame_h, page, mode="shrink"))
        if i < len(data):
            story.append(PageBreak())

    doc.build(story)
    print(f"PDF enregistré : {path}")
    return path


# ---------------------------------------------------------------------------
# 7. Programme principal
# ---------------------------------------------------------------------------
def collect(subjects=SUBJECTS, use_web=True, pause=2):
    data = []
    for s in subjects:
        print(f"Collecte : {s['name']}")
        wiki = get_wikipedia_content(s)
        links = search_web_resources(s["query"]) if use_web else []
        if not links:
            links = wikipedia_external_links(wiki)
            if links:
                print(f"  {len(links)} lien(s) repris de Wikipédia")
        data.append({"name": s["name"], "wiki": wiki, "links": links})
        time.sleep(pause)  # ne pas surcharger les serveurs
    return data


def main():
    ap = argparse.ArgumentParser(description="Fiches des matières (une page par matière) en PDF.")
    ap.add_argument("--out", default=DEFAULT_OUT, help="fichier PDF de sortie")
    ap.add_argument("--no-web", action="store_true",
                    help="ne pas interroger DuckDuckGo (liens repris de Wikipédia)")
    ap.add_argument("--import", dest="do_import", action="store_true",
                    help="importer et indexer le PDF dans l'application (remplace l'ancienne version)")
    ap.add_argument("--category", default="Matières", help="catégorie dans l'application")
    ap.add_argument("--owner", default="admin", help="compte propriétaire dans l'application")
    args = ap.parse_args()

    data = collect(use_web=not args.no_web)
    missing = [d["name"] for d in data if not d["wiki"]]
    if missing:
        print("Sans description : " + ", ".join(missing))
    path = build_pdf(data, args.out)

    if args.do_import:
        sys.path.insert(0, PROJECT_DIR)
        from scripts.import_folder import import_files
        import_files([path], owner=args.owner, category=args.category, replace=True)


if __name__ == "__main__":
    main()
