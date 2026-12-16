# Rapport de projet — Assistant documentaire RAG

> Brouillon. Les passages entre crochets **[À compléter]** dépendent des mesures
> faites sur vos machines avec le vrai corpus, le modèle e5 et Ollama.

## 1. Contexte et objectif

L'application de gestion documentaire existante permettait de téléverser,
consulter et supprimer des PDF, avec des rôles utilisateur et administrateur.
Son assistant répondait par mots-clés sur l'utilisation de l'interface.

Objectif : permettre de **poser des questions en langage naturel sur le contenu
des documents** et d'obtenir une réponse **fondée uniquement sur ces documents**,
avec la **référence précise** (document et page), y compris pour des questions
complémentaires qui s'appuient sur l'échange précédent.

Contraintes retenues : exécution **100 % locale** (pas de données envoyées à un
service externe), modèles open source, documents PDF et PPTX, interface en français.

## 2. Architecture

Approche **RAG** (Retrieval-Augmented Generation) en deux temps :

1. **Indexation** (à chaque téléversement, en arrière-plan) : extraction du texte →
   découpage en passages (chunks) → vecteurs (embeddings) → base vectorielle.
2. **Question** : reformulation si c'est une question de suivi → recherche des
   passages les plus proches → génération par le LLM avec ces seuls passages →
   réponse et sources.

Le schéma et le rôle de chaque module figurent dans le `README.md`.
Les trois livrables s'emboîtent par deux fonctions :

- `ingest(fichier)` → liste de chunks `{id, text, embedding, metadata}` (Membre 1)
- `answer(question, historique)` → `{answer, sources[{document, page, extrait, score}], found}` (Membre 2)
- l'application Flask appelle `rag.index_document()` (qui utilise `ingest`) et `rag.answer()` (Membre 3).

## 3. Choix techniques

| Étape | Choix | Justification |
|---|---|---|
| Extraction PDF | PyMuPDF, ordre de lecture (`sort=True`) | Rapide, fiable, donne le numéro de page |
| Extraction PPTX | python-pptx : titre, zones de texte, groupes, **tableaux**, **notes** | 1 diapositive = 1 « page » citable |
| OCR | Tesseract `fra+eng`, à 300 dpi, si une page a < 25 caractères | Ne coûte rien sur les PDF texte, rattrape les scans |
| Nettoyage | Ligatures (fi, ti…), césures, espaces | Certains PDF encodent « ti » en « Ɵ » (« CondiƟons ») |
| Chunking | Par page, paragraphes puis phrases, 900 caractères, chevauchement 150 | Un chunk n'est jamais à cheval sur deux pages, donc la citation de page reste exacte |
| Embeddings | `intfloat/multilingual-e5-base` (768 dim.), préfixes `passage:`/`query:`, normalisés | Multilingue (questions FR sur cours EN), bon rapport qualité/taille, tourne sur CPU |
| Base vectorielle | ChromaDB persistant, distance cosinus, filtre par `doc_id` | Simple, sans serveur, suppression par métadonnée |
| LLM | Ollama, Mistral 7B ou Qwen 2.5 7B, température 0,1 | Local, gratuit, comparaison simple en changeant une variable |
| Interface | Flask existant (au lieu de Streamlit prévu initialement) | Réutilise comptes, rôles et gestion des documents déjà développés et testés |

**Pourquoi Flask plutôt que Streamlit** : l'application existante gère déjà
l'authentification, les rôles et le cycle de vie des documents. Passer à
Streamlit aurait demandé de tout refaire. Le chat a été intégré comme un
panneau de l'interface, agrandissable en plein écran.

## 4. Réduction des hallucinations

Plusieurs garde-fous se cumulent :

1. **Seuil de pertinence** (`RAG_MAX_DISTANCE`) : si aucun passage n'est assez
   proche de la question, le LLM **n'est pas appelé** et la réponse est la phrase
   fixe « Je ne trouve pas cette information dans les documents disponibles. »
2. **Prompt strict** (`rag/prompts.py`) : réponse uniquement à partir du CONTEXTE,
   aucune connaissance externe, phrase de refus imposée, réponse partielle
   signalée comme telle.
3. **Citations obligatoires** : les extraits sont numérotés `[1]…[k]` et le modèle
   doit citer après chaque affirmation. Le code **supprime les numéros inventés**
   et ne renvoie que les sources effectivement citées.
4. **Température 0,1** pour limiter la créativité.
5. **Transparence** : chaque source affiche l'extrait utilisé et ouvre le PDF à
   la page citée, pour que l'utilisateur puisse vérifier.

## 5. Questions complémentaires

L'historique (6 derniers échanges) est envoyé à chaque question. Avant la
recherche, le LLM **reformule la question de suivi en question autonome**
(« Et quel est son inconvénient ? » → « Quel est l'inconvénient du tri fusion ? »),
sinon la recherche sémantique ne retrouverait pas le bon passage. Les anciens
numéros de citation sont retirés de l'historique pour ne pas être confondus avec
ceux du nouveau contexte.

## 6. Interface

- Liste des documents avec un **statut d'indexation** (en attente, indexé avec
  le nombre de passages, erreur avec le message), actualisé automatiquement.
- Bouton de **réindexation** (propriétaire ou administrateur).
- PPTX : badge, téléchargement (non affichable dans le navigateur).
- Chat : état du modèle (Ollama disponible ou non), citations `[n]` cliquables,
  liste des sources dépliable avec extrait, bouton « Ouvrir » qui affiche le PDF
  **à la page citée**, option « Limiter au document affiché », nouvelle conversation.

[À compléter : captures d'écran de la liste des documents et d'un échange avec sources.]

## 7. Corpus

[À compléter : liste finale, nombre de pages et de chunks, temps d'indexation.]

| Document | Source | Licence | Pages | Chunks | Temps d'indexation |
|---|---|---|---|---|---|
| MIT 6.006 (Spring 2008), cours 1 à 6 | MIT OpenCourseWare | CC BY-NC-SA 4.0 | | | |
| Introduction to Computer Science | OpenStax | CC BY 4.0 | | | |
| Introduction to Python Programming | OpenStax | CC BY 4.0 | | | |

## 8. Protocole d'évaluation

Jeu de **[30 à 40]** questions (`eval/questions_corpus.json`) réparties en :
factuelles (≈60 %), synthèse (≈15 %), suivi avec historique (≈15 %),
hors corpus et pièges à prémisse fausse (≈10 %). Pour chacune : document et
pages attendus, mots-clés attendus.

Mesures automatiques (`scripts/evaluate.py`) :

- **Recherche** : `doc@5`, `page@5` (le bon passage est-il parmi les 5 retrouvés ?), rang moyen.
- **Réponse** : couverture des mots-clés, `citation_ok` (une source citée est la bonne page),
  taux de **refus correct** (hors corpus) et de **faux refus** (dans le corpus), latence.
- **Calibrage du seuil** : distance moyenne des bons passages contre distance
  des meilleurs passages pour les questions hors corpus.

Mesure humaine : chaque réponse est notée **0** (fausse ou hallucinée),
**1** (partielle) ou **2** (correcte et correctement sourcée), par deux membres
de l'équipe ; les désaccords sont discutés.

## 9. Résultats

### 9.1 Recherche

Contrôle sur le corpus de démo (12 questions, embedder de substitution des
tests, **pas e5**) : `doc@5 = 1,0`, `page@5 = 1,0`, rang moyen 1,1. Ce résultat
valide la chaîne extraction → chunking → stockage → filtrage, pas la qualité
sémantique. [À compléter avec e5 sur le vrai corpus.]

### 9.2 Comparaison Mistral / Qwen

[À compléter : coller `eval/resultats/<date>/resume.md`.]

| Métrique | Mistral 7B | Qwen 2.5 7B |
|---|---|---|
| Note humaine moyenne (0-2) | | |
| Mots-clés | | |
| Citation correcte | | |
| Refus correct (hors corpus) | | |
| Faux refus | | |
| Latence moyenne (s) | | |
| Respect de la langue (FR) | | |

### 9.3 Analyse des erreurs

[À compléter : 3 à 5 exemples commentés (bonne réponse, mauvaise page, refus à
tort, hallucination éventuelle) et leur cause : chunking, seuil, prompt, modèle.]

## 10. Limites

- Les **tableaux et formules** des PDF sont extraits en texte brut et perdent leur structure.
- Les **images et schémas** ne sont pas compris (seul leur texte OCR l'est).
- Le seuil de distance dépend du modèle d'embeddings et du corpus : il doit être recalibré.
- Un LLM 7B sur CPU met **[X]** s par réponse ; un GPU est conseillé pour la démo.
- Les métriques par mots-clés sont approximatives, d'où la notation humaine.

## 11. Perspectives

Reclassement des passages (cross-encoder, par ex. `bge-reranker`), recherche
hybride mots-clés + vecteurs (BM25), réponses en streaming, aperçu des PPTX
converties en PDF, découpage tenant compte des titres de sections.

## 12. Répartition du travail

| Membre | Phases | Livrables |
|---|---|---|
| Membre 1 | 2-3 : ingestion et données | `rag/extraction.py`, `chunking.py`, `embeddings.py`, `ingest.py`, scripts de corpus |
| Membre 2 | 4-5 : recherche et LLM | `rag/store.py`, `llm.py`, `prompts.py`, `answer.py`, comparaison des modèles |
| Membre 3 | 6-8 : interface, tests, documentation | intégration `app.py`, interface, `eval/`, `scripts/evaluate.py`, tests, rapport, présentation |
