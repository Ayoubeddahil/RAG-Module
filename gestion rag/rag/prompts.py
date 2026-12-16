"""Prompts du système RAG (Membre 2).

Principes anti-hallucination :
1. Le modèle ne reçoit que les extraits retrouvés, numérotés [1], [2]...
2. Il doit citer le numéro de l'extrait après chaque affirmation.
3. Si l'information n'y est pas, il doit renvoyer une phrase de refus fixe
   (détectable par le code et par l'évaluation).
4. Température basse (0.1) pour limiter la créativité.
"""

NOT_FOUND = "Je ne trouve pas cette information dans les documents disponibles."

SYSTEM_PROMPT = f"""Tu es un assistant documentaire. Tu réponds aux questions \
UNIQUEMENT à partir des extraits de documents fournis dans le CONTEXTE.

Règles strictes :
- N'utilise aucune connaissance extérieure au CONTEXTE, même si tu connais la réponse.
- Après chaque phrase qui s'appuie sur un extrait, ajoute sa référence entre crochets, \
par exemple [1] ou [2][3]. N'invente jamais de numéro de référence.
- Si le CONTEXTE ne contient pas la réponse, réponds exactement : « {NOT_FOUND} » \
et rien d'autre.
- Si le CONTEXTE ne contient qu'une partie de la réponse, donne cette partie et \
précise ce qui manque.
- Réponds dans la langue de la question, même si les extraits sont dans une autre langue.
- Sois clair et concis. Utilise des listes si cela aide la lecture."""

CONDENSE_PROMPT = """Voici une conversation puis une question de suivi. \
Réécris la question de suivi en une question autonome et complète, compréhensible \
sans la conversation (remplace les pronoms et références implicites). \
Ne réponds pas à la question. Renvoie uniquement la question réécrite, dans sa langue d'origine.

Conversation :
{history}

Question de suivi : {question}

Question autonome :"""


def format_context(hits) -> str:
    blocks = []
    for i, h in enumerate(hits, start=1):
        m = h["metadata"]
        blocks.append(f"[{i}] Document : {m['doc_name']} — page {m['page']}\n{h['text']}")
    return "\n\n---\n\n".join(blocks)


def build_messages(question: str, hits, history=None):
    """Messages pour /api/chat d'Ollama : système, historique, puis contexte + question."""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for turn in history or []:
        messages.append({"role": turn["role"], "content": turn["content"]})
    messages.append({
        "role": "user",
        "content": f"CONTEXTE :\n\n{format_context(hits)}\n\n=====\n\nQUESTION : {question}",
    })
    return messages


def format_history(history) -> str:
    lines = []
    for turn in history:
        who = "Utilisateur" if turn["role"] == "user" else "Assistant"
        lines.append(f"{who} : {turn['content']}")
    return "\n".join(lines)
