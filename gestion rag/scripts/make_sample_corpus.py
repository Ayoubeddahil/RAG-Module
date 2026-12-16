"""Génère un petit corpus de démonstration en français (3 documents).

Il sert aux tests automatiques et à vérifier le pipeline en quelques secondes,
avant d'indexer le vrai corpus (OpenStax, MIT OCW) :
  - guide_securite_laboratoire.pdf : PDF texte de 3 pages
  - cours_algorithmes.pptx         : présentation de 4 diapositives (+ notes, tableau)
  - procedure_conges_scan.pdf      : PDF scanné (image seule) -> teste l'OCR

Usage : python scripts/make_sample_corpus.py [dossier_sortie]
"""
import os
import sys

SECURITE = [
    ("Guide de sécurité du laboratoire - Règles générales",
     "Le port des lunettes de protection est obligatoire dans toutes les salles de travaux pratiques. "
     "La blouse en coton doit être fermée et les cheveux longs attachés.\n\n"
     "Il est interdit de manger ou de boire dans le laboratoire. Les téléphones doivent rester "
     "dans les casiers situés à l'entrée du bâtiment.\n\n"
     "Tout étudiant doit avoir suivi la formation sécurité de deux heures avant sa première séance."),
    ("Produits chimiques",
     "Les produits chimiques sont stockés dans l'armoire ventilée de la salle 104. "
     "Les acides et les bases sont rangés sur des étagères séparées.\n\n"
     "Chaque flacon ouvert doit porter la date d'ouverture et le nom de l'utilisateur. "
     "Les déchets chimiques sont versés dans les bidons de collecte jaunes, jamais dans l'évier.\n\n"
     "La fiche de données de sécurité de chaque produit est consultable sur le poste informatique de la salle 104."),
    ("Procédure en cas d'incendie",
     "En cas d'incendie, déclenchez l'alarme la plus proche puis évacuez par l'escalier de secours. "
     "N'utilisez jamais l'ascenseur.\n\n"
     "Le point de rassemblement est le parking B, devant la cafétéria. Le responsable d'évacuation "
     "fait l'appel des présents à l'aide de la liste de la séance.\n\n"
     "Les extincteurs à CO2 se trouvent à côté de chaque porte de salle. Le numéro d'urgence interne est le 2222."),
]

SLIDES = [
    ("Algorithmes de tri et de recherche", ["Cours d'algorithmique — Semaine 3", "Objectif : comparer les complexités"],
     "Rappeler aux étudiants de relire le chapitre 2 avant le TD."),
    ("Le tri fusion", ["Principe : diviser pour régner", "On coupe le tableau en deux moitiés, on les trie puis on les fusionne",
                       "Complexité : O(n log n) dans tous les cas", "Inconvénient : mémoire supplémentaire en O(n)"], None),
    ("La recherche dichotomique", ["Nécessite un tableau trié", "On compare avec l'élément du milieu et on élimine une moitié",
                                   "Complexité : O(log n)"],
     "Exemple : un tableau d'un million d'éléments demande au plus 20 comparaisons."),
    ("Tableau comparatif", None, None),
]

CONGES = ("PROCÉDURE DE DEMANDE DE CONGÉS\n\n"
          "La demande de congés doit être déposée au moins 15 jours avant la date de départ "
          "sur le portail RH.\n\n"
          "Le responsable hiérarchique dispose de 5 jours ouvrés pour valider ou refuser la demande.\n\n"
          "Les congés non pris au 31 mai sont perdus, sauf accord écrit de la direction.")


def make_pdf(path):
    import pymupdf

    doc = pymupdf.open()
    for title, body in SECURITE:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(60, 60, 540, 110), title, fontsize=16, fontname="hebo")
        page.insert_textbox(pymupdf.Rect(60, 120, 540, 780), body, fontsize=11, fontname="helv")
    doc.save(path)


def make_scanned_pdf(path):
    """Crée un PDF texte, le rastérise, puis garde uniquement l'image (comme un scan)."""
    import pymupdf

    src = pymupdf.open()
    page = src.new_page()
    page.insert_textbox(pymupdf.Rect(60, 60, 540, 780), CONGES, fontsize=14, fontname="helv")
    pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    out = pymupdf.open()
    img_page = out.new_page(width=page.rect.width, height=page.rect.height)
    img_page.insert_image(img_page.rect, stream=pix.tobytes("jpeg", jpg_quality=75))
    out.save(path)


def make_pptx(path):
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    for title, bullets, notes in SLIDES:
        slide = prs.slides.add_slide(prs.slide_layouts[1] if bullets else prs.slide_layouts[5])
        slide.shapes.title.text = title
        if bullets:
            tf = slide.placeholders[1].text_frame
            tf.text = bullets[0]
            for b in bullets[1:]:
                tf.add_paragraph().text = b
        else:
            rows = [("Algorithme", "Complexité", "Mémoire"), ("Tri fusion", "O(n log n)", "O(n)"),
                    ("Tri rapide", "O(n log n) en moyenne, O(n²) au pire", "O(log n)"),
                    ("Recherche dichotomique", "O(log n)", "O(1)")]
            table = slide.shapes.add_table(len(rows), 3, Inches(0.5), Inches(1.8), Inches(9), Inches(2.5)).table
            for r, row in enumerate(rows):
                for c, val in enumerate(row):
                    table.cell(r, c).text = val
        if notes:
            slide.notes_slide.notes_text_frame.text = notes
    prs.save(path)


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    files = {
        "guide_securite_laboratoire.pdf": make_pdf,
        "cours_algorithmes.pptx": make_pptx,
        "procedure_conges_scan.pdf": make_scanned_pdf,
    }
    for name, fn in files.items():
        fn(os.path.join(out_dir, name))
        print("créé :", os.path.join(out_dir, name))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "corpus", "demo"))
