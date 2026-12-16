"""Importe tout un dossier de PDF/PPTX dans l'application et les indexe (Membre 1).

Les documents apparaissent ensuite dans l'interface comme s'ils avaient été
téléversés par le compte indiqué (admin par défaut). L'indexation est faite
ici, de façon synchrone, avec une barre de progression simple.

Usage :
  python scripts/import_folder.py corpus/raw --category "Corpus démo"
  python scripts/import_folder.py corpus/demo --owner admin
  python scripts/import_folder.py corpus/matieres --replace   # remplace les versions déjà importées
"""
import argparse
import os
import shutil
import sys
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as webapp  # noqa: E402

SUPPORTED = (".pdf", ".pptx")


def _delete_document(conn, row):
    """Supprime l'ancienne version : fichier, passages ChromaDB et ligne en base."""
    path = os.path.join(webapp.UPLOAD_FOLDER, row["stored_name"])
    if os.path.exists(path):
        os.remove(path)
    webapp.safe_remove_from_index(row["id"])
    conn.execute("DELETE FROM documents WHERE id=?", (row["id"],))
    conn.commit()


def import_files(paths, owner="admin", category="Corpus", replace=False):
    """Importe et indexe une liste de fichiers. Renvoie le nombre de fichiers indexés."""
    webapp.init_db()
    conn = webapp.get_db()
    user = conn.execute("SELECT id FROM users WHERE username=?", (owner,)).fetchone()
    if user is None:
        conn.close()
        sys.exit(f"Utilisateur « {owner} » introuvable.")

    paths = [p for p in paths if os.path.splitext(p)[1].lower() in SUPPORTED]
    done = 0
    for i, path in enumerate(paths, start=1):
        name = os.path.basename(path)
        existing = conn.execute("SELECT id, stored_name FROM documents WHERE original_name=?", (name,)).fetchall()
        if existing and not replace:
            print(f"[{i}/{len(paths)}] déjà importé : {name} (ajoutez --replace pour le mettre à jour)")
            continue
        for row in existing:
            print(f"[{i}/{len(paths)}] remplacement de l'ancienne version de {name}")
            _delete_document(conn, row)

        ext = os.path.splitext(name)[1].lower().lstrip(".")
        doc_id = str(uuid.uuid4())
        stored = f"{doc_id}.{ext}"
        dest = os.path.join(webapp.UPLOAD_FOLDER, stored)
        shutil.copyfile(path, dest)
        conn.execute(
            "INSERT INTO documents (id, original_name, stored_name, category, size_bytes, uploaded_at, "
            "owner_id, file_type, index_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')",
            (doc_id, name, stored, category, os.path.getsize(dest),
             datetime.now(timezone.utc).isoformat(), user["id"], ext))
        conn.commit()
        print(f"[{i}/{len(paths)}] indexation de {name} ...", flush=True)
        webapp.index_job(doc_id)
        row = conn.execute("SELECT index_status, chunk_count, index_error FROM documents WHERE id=?",
                           (doc_id,)).fetchone()
        error = f" : {row['index_error']}" if row["index_error"] else ""
        print(f"    -> {row['index_status']} ({row['chunk_count']} passages){error}")
        done += row["index_status"] == "indexed"
    conn.close()
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--owner", default="admin", help="nom d'utilisateur propriétaire")
    ap.add_argument("--category", default="Corpus")
    ap.add_argument("--replace", action="store_true",
                    help="remplace un document déjà importé sous le même nom")
    args = ap.parse_args()
    files = sorted(os.path.join(args.folder, f) for f in os.listdir(args.folder))
    import_files(files, owner=args.owner, category=args.category, replace=args.replace)


if __name__ == "__main__":
    main()
