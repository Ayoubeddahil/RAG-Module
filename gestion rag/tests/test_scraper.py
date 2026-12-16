"""Tests du script de collecte des matières, avec Wikipédia et DuckDuckGo simulés."""
import pymupdf
import pytest

from scripts import scrape_courses_to_pdf as sc

ARTICLES = {
    "Optimisation combinatoire": (
        "L’optimisation combinatoire est une branche de l'optimisation en mathématiques appliquées. " * 4
        + "\n\n== Définition ==\nUne fonction f : 2^N → ℝ est appelée fonction objectif. " * 3
        + "\n\n== Exemple ==\nLe problème du voyageur de commerce demande (23!)/2 ≈ 2,5×10^22 trajets. " * 3
        + "\n\n== Références ==\nCette section doit être ignorée."),
    "Langage formel": "Un langage formel est un ensemble de mots sur un alphabet fini. " * 8,
    "Calculabilité": "La théorie de la calculabilité est une branche de la logique mathématique. " * 8,
}


class FakeResponse:
    def __init__(self, json_data=None, text="", status=200):
        self._json, self.text, self.status_code, self.headers = json_data, text, status, {}

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise sc.requests.HTTPError(str(self.status_code))


def fake_request(method, url, timeout=None, params=None, data=None):
    if "duckduckgo" in url:
        # Page renvoyée quand DuckDuckGo détecte un script
        return FakeResponse(text="<html><body>anomaly detected</body></html>", status=202)
    if params.get("list") == "search":
        q = params["srsearch"]
        hit = "Calculabilité" if "calculabilité" in q.lower() else None
        return FakeResponse({"query": {"search": [{"title": hit}] if hit else []}})
    title = params["titles"]
    if params.get("prop") == "extlinks":
        return FakeResponse({"query": {"pages": [{"title": title, "extlinks": [
            {"url": "https://web.archive.org/x"}, {"url": "//www.inria.fr/fr/optimisation"},
            {"url": "https://www.inria.fr/autre-page"}, {"url": "https://ocw.mit.edu/courses/6-046j"}]}]}})
    if title in ARTICLES:
        return FakeResponse({"query": {"pages": [{"title": title, "extract": ARTICLES[title]}]}})
    return FakeResponse({"query": {"pages": [{"title": title, "missing": True}]}})


@pytest.fixture
def fake_web(monkeypatch):
    monkeypatch.setattr(sc.session, "request", fake_request)


def test_sections_skip_references_and_dangling_lists():
    text = ("Intro assez longue. " * 5 + "\n== Statut ==\nLes pays où l'anglais est la première langue :"
            "\n== Références ==\nÀ ignorer.")
    sections = sc.select_sections(text, 3800)
    assert [h for h, _ in sections] == ["Présentation"]          # « Statut : » vide et Références retirés


def test_long_paragraph_is_cut_at_a_sentence():
    text = "Première phrase complète. " * 40
    (heading, paras), = sc.select_sections(text, 500)
    assert paras[0].endswith(".") and len(paras[0]) <= 500


def test_double_subject_combines_two_articles(fake_web):
    subject = {"name": "Théorie des langages et calculabilité", "query": "x",
               "wiki": ["Langage formel", "Théorie de la calculabilité"]}   # 2e titre trouvé par recherche
    wiki = sc.get_wikipedia_content(subject)
    assert [a["title"] for a in wiki["articles"]] == ["Langage formel", "Calculabilité"]
    assert wiki["sections"][0][0].startswith("Langage formel — ")


def test_blocked_duckduckgo_falls_back_to_wikipedia_links(fake_web):
    data = sc.collect([sc.SUBJECTS[0]], pause=0)
    urls = [link["url"] for link in data[0]["links"]]
    assert urls == ["https://www.inria.fr/fr/optimisation", "https://ocw.mit.edu/courses/6-046j"]


def test_duckduckgo_results_are_parsed(monkeypatch):
    html = ('<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg='
            'https%3A%2F%2Fexample.org%2Fcours.pdf&rut=1">Cours</a>'
            '<a class="result__snippet">Un cours complet</a></div>')
    monkeypatch.setattr(sc.session, "request", lambda *a, **k: FakeResponse(text=html))
    assert sc.search_web_resources("q") == [
        {"title": "Cours", "url": "https://example.org/cours.pdf", "snippet": "Un cours complet"}]


def test_pdf_has_one_page_per_subject_and_no_missing_glyphs(fake_web, tmp_path):
    subjects = [sc.SUBJECTS[0], {"name": "Matière inconnue", "query": "rien", "wiki": "Rien"}]
    path = sc.build_pdf(sc.collect(subjects, use_web=False, pause=0), str(tmp_path / "m.pdf"))
    doc = pymupdf.open(path)
    assert doc.page_count == 2
    text = doc[0].get_text()
    assert "1. Optimisation combinatoire" in text and "Références" not in text
    assert "L’optimisation" in text                              # apostrophe typographique gardée
    assert "ℝ" in text or "→ R" in text or "-> R" in text        # symbole affiché ou remplacé, jamais ■
    assert "Aucune description trouvée" in doc[1].get_text()


def test_safe_keeps_urls_and_removes_empty_phonetics():
    safe = sc.make_safe({ord(c) for c in "abcdefghijklmnopqrstuvwxyz:/.() ,'É"})
    assert safe("https://fr.wikipedia.org/wiki/x", clean=False) == "https://fr.wikipedia.org/wiki/x"
    assert safe("anglais (ˈɪŋ) , /ˈɪŋ/ fin") == "anglais  ,  fin"
