# Gestion documentaire + assistant RAG

Application Flask de gestion de documents **PDF et PPTX** avec un assistant de
questions-réponses : les réponses sont générées **uniquement à partir du contenu
des documents**, avec les **références (document + page)**.

- Recherche sémantique : `intfloat/multilingual-e5-base` + ChromaDB
- Génération : LLM local via Ollama (Mistral ou Qwen)
- Comptes et rôles (utilisateur / administrateur) conservés de la version précédente

## Architecture

```
Téléversement ─► rag.ingest()  ─────────────► ChromaDB (instance/chroma)
 (PDF/PPTX)      extraction PyMuPDF / python-pptx      ▲
                 OCR Tesseract si page sans texte      │ recherche (top-k, seuil)
                 chunking + métadonnées                │
                 embeddings e5 « passage: »            │
                                                       │
Question ──────► rag.answer() ── reformulation (suivi) ┘
 + historique                    embeddings e5 « query: »
                                 prompt « contexte uniquement » ─► Ollama
                                 ◄── réponse avec [1][2] ─► sources {document, page, extrait}
```

| Dossier / fichier | Rôle | Responsable |
|---|---|---|
| `rag/extraction.py` | Texte PDF (PyMuPDF), PPTX (titres, zones, tableaux, notes), OCR Tesseract | Membre 1 |
| `rag/chunking.py` | Découpage par page, paragraphes puis phrases, chevauchement, métadonnées | Membre 1 |
| `rag/embeddings.py` | multilingual-e5-base avec préfixes `passage:` / `query:` | Membre 1 |
| `rag/ingest.py` | **`ingest(fichier)` → chunks + embeddings** | Membre 1 |
| `scripts/download_corpus.py`, `corpus/sources.csv` | Corpus OpenStax / MIT OCW | Membre 1 |
| `rag/store.py` | ChromaDB : ajout, suppression, recherche cosinus, filtre par document | Membre 2 |
| `rag/llm.py` | Client Ollama | Membre 2 |
| `rag/prompts.py` | Prompt anti-hallucination, phrase de refus | Membre 2 |
| `rag/answer.py` | **`answer(question, historique)` → réponse + sources** | Membre 2 |
| `app.py`, `templates/`, `static/` | Gestion des documents, indexation en arrière-plan, chat avec sources | Membre 3 |
| `eval/`, `scripts/evaluate.py` | Jeu de questions, métriques, comparaison des modèles | Membres 2 et 3 |
| `scripts/scrape_courses_to_pdf.py` | Fiches des matières depuis Wikipédia, une page par matière | Membre 1 |
| `tests/` | 45 tests automatiques (pytest) | Tous |
| `docs/RAPPORT.md` | Brouillon du rapport final | Membre 3 |

## Installation

### 1. Python

```bash
cd gestion-pdf
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Linux/macOS
pip install -r requirements.txt
```

Le modèle d'embeddings (~1,1 Go) est téléchargé automatiquement depuis Hugging
Face lors de la première indexation.

### 2. Tesseract (OCR des PDF scannés)

- Windows : installeur « UB Mannheim » (https://github.com/UB-Mannheim/tesseract/wiki),
  cocher la langue **French**, puis ajouter `C:\Program Files\Tesseract-OCR` au PATH.
- Ubuntu : `sudo apt install tesseract-ocr tesseract-ocr-fra`
- macOS : `brew install tesseract tesseract-lang`

Sans Tesseract, l'application fonctionne : seules les pages scannées restent vides.

### 3. Ollama (LLM local)

Installer Ollama (https://ollama.com), puis :

```bash
ollama pull mistral          # 7B, ~4,1 Go
ollama pull qwen2.5:7b       # pour la comparaison
```

Compter 8 Go de RAM minimum. Sur une machine modeste, essayer `qwen2.5:3b`.
Si Ollama n'est pas lancé, l'assistant affiche les passages trouvés au lieu
d'une réponse rédigée (mode dégradé signalé dans l'interface).

### 4. Lancer

```bash
python app.py
```

Ouvrir http://localhost:5000. Compte initial : `admin` / `admin123` (connexion
administrateur), **à changer**.

Les documents déjà présents dans `uploads/` (version précédente) sont indexés
automatiquement au démarrage.

## Corpus de démonstration

```bash
# Petit corpus en français (3 documents, dont un scanné) pour tester en 1 minute
python scripts/make_sample_corpus.py
python scripts/import_folder.py corpus/demo --category "Démo"

# Corpus réel : cours MIT 6.006 + manuels OpenStax (licences dans corpus/sources.csv)
python scripts/download_corpus.py --max-pages 120
python scripts/import_folder.py corpus/raw --category "Cours"
```

Un manuel OpenStax complet (500+ pages) prend plusieurs minutes à indexer sur CPU.
`--max-pages` tronque les PDF pour une démo plus rapide. Les documents sont en
anglais : poser les questions en français fonctionne car e5 est multilingue, et
le prompt demande de répondre dans la langue de la question.

### Fiches des matières (Wikipédia)

`scripts/scrape_courses_to_pdf.py` crée `corpus/matieres/matieres.pdf` : **une page
par matière** (présentation tirée de Wikipédia + ressources en ligne). L'assistant
cite donc « matieres.pdf, page N » pour la matière N.

```bash
python scripts/scrape_courses_to_pdf.py            # crée le PDF
python scripts/scrape_courses_to_pdf.py --import   # crée le PDF et l'indexe (remplace l'ancienne version)
```

- La liste des matières est `SUBJECTS` en haut du script. `wiki` peut être une
  liste de titres pour une matière double (ex. « Langage formel » + « Calculabilité »).
- Remplacez `votre.email@exemple.com` dans `HEADERS` par votre adresse : Wikipédia
  demande un User-Agent avec contact.
- DuckDuckGo bloque souvent les scripts : les liens sont alors repris des liens
  externes de l'article Wikipédia. `--no-web` saute directement DuckDuckGo.
- Le texte vient de Wikipédia : à vérifier, ce n'est pas le contenu officiel de vos cours.

## Évaluation et comparaison des modèles

```bash
# Recherche seule (sans LLM) sur le corpus de démo
python scripts/evaluate.py --corpus corpus/demo --questions eval/questions_demo.json --retrieval-only

# Pipeline complet, Mistral contre Qwen, sur l'index de l'application
python scripts/evaluate.py --questions eval/questions_corpus.json --models mistral,qwen2.5:7b
```

Les résultats (`eval/resultats/<date>/`) contiennent un CSV par modèle avec une
colonne `note_humaine` à remplir (0 / 1 / 2) et un `resume.md` à coller dans le
rapport. Le modèle `eval/questions_corpus_modele.json` sert de base pour écrire
les 30 à 40 questions du vrai corpus.

## Tests

```bash
python -m pytest -q
```

Les tests n'ont besoin ni d'Internet, ni du modèle e5, ni d'Ollama : ils
utilisent un embedder de substitution (`RAG_EMBEDDING_MODEL=hash`) et un faux LLM.

## Configuration (variables d'environnement)

| Variable | Défaut | Effet |
|---|---|---|
| `OLLAMA_MODEL` | `mistral` | Modèle utilisé par l'assistant |
| `OLLAMA_URL` | `http://localhost:11434` | Adresse d'Ollama |
| `RAG_EMBEDDING_MODEL` | `intfloat/multilingual-e5-base` | Modèle d'embeddings |
| `RAG_TOP_K` | `5` | Passages envoyés au LLM |
| `RAG_MAX_DISTANCE` | `0.25` | Seuil de pertinence (à calibrer avec `evaluate.py`) |
| `RAG_CHUNK_SIZE` / `RAG_CHUNK_OVERLAP` | `900` / `150` | Taille des chunks (caractères) |
| `RAG_OCR_LANG` | `fra+eng` | Langues Tesseract |
| `RAG_HISTORY_TURNS` | `6` | Échanges conservés pour les questions de suivi |
| `MAX_UPLOAD_MB` | `100` | Taille maximale d'un fichier |
| `FLASK_SECRET_KEY`, `DEFAULT_ADMIN_PASSWORD` | — | Voir « Sécurité » |
| `HOST` / `PORT` / `FLASK_DEBUG` | `127.0.0.1` / `5000` / off | Serveur |

Changer `RAG_EMBEDDING_MODEL` ou la taille des chunks impose de réindexer :
supprimer `instance/chroma/` puis relancer l'application.

## Rôles et sécurité

- **Utilisateur** : consulter et interroger tous les documents, téléverser,
  supprimer et réindexer uniquement ses propres documents.
- **Administrateur** : tous les droits sur les documents et gestion des utilisateurs.
- Droits vérifiés côté serveur ; mots de passe hachés (Werkzeug) ; fichiers
  stockés sous un UUID ; signature du fichier vérifiée au téléversement (`%PDF`, `PK`).
- Le serveur écoute sur `127.0.0.1` par défaut et le débogueur est désactivé.
  Pour une démo en réseau : `HOST=0.0.0.0`, **jamais** avec `FLASK_DEBUG=1`.
- Définir `FLASK_SECRET_KEY` (longue valeur aléatoire) hors démonstration.
