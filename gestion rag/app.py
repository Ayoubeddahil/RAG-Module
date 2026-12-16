import logging
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from functools import wraps

from flask import Flask, request, jsonify, render_template, send_from_directory, abort, session, redirect
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

import rag
from rag import indexer
from rag.llm import get_llm
from rag.store import get_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
DB_PATH = os.path.join(BASE_DIR, "instance", "documents.db")
ALLOWED_EXTENSIONS = {"pdf", "pptx"}
# Les manuels OpenStax complets dépassent souvent 25 Mo.
MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_MB", "100")) * 1024 * 1024
MAX_CHAT_MESSAGE = 1000

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY", "change-this-secret-key-in-production")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            created_at TEXT NOT NULL,
            session_version INTEGER NOT NULL DEFAULT 1
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            original_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            category TEXT DEFAULT '',
            size_bytes INTEGER NOT NULL,
            uploaded_at TEXT NOT NULL,
            owner_id TEXT,
            file_type TEXT NOT NULL DEFAULT 'pdf',
            index_status TEXT,
            index_error TEXT,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            indexed_at TEXT
        )
    """)
    # Migrations for databases created by earlier versions.
    user_cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
    if "session_version" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1")

    doc_cols = [r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall()]
    if "owner_id" not in doc_cols:
        conn.execute("ALTER TABLE documents ADD COLUMN owner_id TEXT")
    # Colonnes RAG : les documents existants auront index_status NULL et seront
    # indexés automatiquement au démarrage.
    for col, ddl in (("file_type", "TEXT NOT NULL DEFAULT 'pdf'"), ("index_status", "TEXT"),
                     ("index_error", "TEXT"), ("chunk_count", "INTEGER NOT NULL DEFAULT 0"),
                     ("indexed_at", "TEXT")):
        if col not in doc_cols:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {col} {ddl}")

    # Create a default admin only if no admin exists.
    admin = conn.execute("SELECT id FROM users WHERE role='admin' LIMIT 1").fetchone()
    if not admin:
        admin_password = os.environ.get("DEFAULT_ADMIN_PASSWORD", "admin123")
        conn.execute(
            "INSERT INTO users (id, username, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), "admin", generate_password_hash(admin_password),
             "admin", datetime.now(timezone.utc).isoformat())
        )
    conn.commit()
    conn.close()


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def file_extension(filename):
    return filename.rsplit(".", 1)[1].lower()


def display_name(filename):
    """Nom affiché : on garde accents et caractères non latins (secure_filename
    les supprimait, « Procédure.pdf » devenait « Procedure.pdf » et un nom arabe
    devenait « pdf »). Le fichier est stocké sous un UUID, ce nom n'est qu'affiché."""
    name = os.path.basename(filename.replace("\\", "/"))
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return name[:200] or secure_filename(filename) or "document"


def looks_valid(path, ext):
    """Vérifie la signature du fichier, pas seulement son extension."""
    with open(path, "rb") as fh:
        head = fh.read(5)
    return head.startswith(b"%PDF") if ext == "pdf" else head.startswith(b"PK")


# ---------------------------------------------------------------------------
# Indexation RAG
# ---------------------------------------------------------------------------
def _set_index_status(doc_id, status, error=None, chunk_count=None):
    conn = get_db()
    if chunk_count is None:
        conn.execute("UPDATE documents SET index_status=?, index_error=? WHERE id=?",
                     (status, error, doc_id))
    else:
        conn.execute(
            "UPDATE documents SET index_status=?, index_error=?, chunk_count=?, indexed_at=? WHERE id=?",
            (status, error, chunk_count, datetime.now(timezone.utc).isoformat(), doc_id))
    conn.commit()
    conn.close()


def index_job(doc_id):
    """Tâche d'arrière-plan : ingest() + stockage ChromaDB."""
    conn = get_db()
    row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    conn.close()
    if row is None:
        return
    _set_index_status(doc_id, "indexing")
    try:
        stats = rag.index_document(os.path.join(UPLOAD_FOLDER, row["stored_name"]),
                                   doc_id, row["original_name"])
    except Exception as exc:
        log.exception("Indexation échouée pour %s", row["original_name"])
        _set_index_status(doc_id, "error", str(exc)[:300])
        return

    conn = get_db()
    still_there = conn.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchone()
    conn.close()
    if not still_there:  # supprimé pendant l'indexation
        rag.remove_document(doc_id)
        return
    if stats["chunks"] == 0:
        _set_index_status(doc_id, "error", "Aucun texte exploitable (document vide ou image illisible).", 0)
    else:
        _set_index_status(doc_id, "indexed", None, stats["chunks"])
    log.info("Indexé %s : %s", row["original_name"], stats)


def schedule_indexing(doc_id):
    _set_index_status(doc_id, "pending")
    indexer.submit(index_job, doc_id)


def index_pending_documents():
    """Au démarrage : indexe les documents jamais indexés ou interrompus."""
    conn = get_db()
    rows = conn.execute(
        "SELECT id FROM documents WHERE index_status IS NULL OR index_status IN ('pending', 'indexing')"
    ).fetchall()
    conn.close()
    for row in rows:
        schedule_indexing(row["id"])
    return len(rows)


def safe_remove_from_index(doc_id):
    try:
        rag.remove_document(doc_id)
    except Exception:
        log.exception("Suppression de l'index impossible pour %s", doc_id)


def human_size(num_bytes):
    for unit in ["o", "Ko", "Mo", "Go"]:
        if num_bytes < 1024:
            return f"{num_bytes:.0f} {unit}" if unit == "o" else f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} To"


def current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    if not user:
        session.clear()
        return None

    # Every login stores the current session version in the signed cookie.
    # Incrementing a user's version therefore invalidates all of their existing sessions.
    if int(session.get("session_version", 0)) != int(user["session_version"]):
        session.clear()
        return None
    return user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            return jsonify({"error": "Authentification requise."}), 401
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify({"error": "Authentification requise."}), 401
        if user["role"] != "admin":
            return jsonify({"error": "Accès réservé aux administrateurs."}), 403
        return view(*args, **kwargs)
    return wrapped


@app.route("/")
def index():
    if not current_user():
        return redirect("/login/user")
    return render_template("index.html")


@app.route("/login")
def login_page():
    return redirect("/login/user")


@app.route("/login/user")
def login_user_page():
    return render_template("login_user.html")


@app.route("/login/admin")
def admin_login_page():
    return render_template("login_admin.html")


@app.route("/register")
def register_page():
    return render_template("register.html")


@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or request.form
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    requested_role = str(data.get("login_type", "user")).lower()

    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    conn.close()

    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Nom d'utilisateur ou mot de passe incorrect."}), 401

    # Administrators must use the dedicated admin login page.
    if user["role"] == "admin" and requested_role != "admin":
        return jsonify({
            "error": "Les administrateurs doivent utiliser la connexion administrateur."
        }), 403

    # Normal users cannot use the admin login page.
    if requested_role == "admin" and user["role"] != "admin":
        return jsonify({"error": "Ce compte n'a pas les droits administrateur."}), 403

    session.clear()
    session["user_id"] = user["id"]
    session["session_version"] = int(user["session_version"])
    return jsonify({"message": "Connexion réussie.", "role": user["role"], "username": user["username"]})


@app.route("/api/chat", methods=["POST"])
@login_required
def chat():
    """Assistant RAG : répond à partir des documents indexés, avec citations.

    Corps JSON :
        message  : question de l'utilisateur
        history  : [{"role": "user"|"assistant", "content": "..."}] (tours précédents)
        doc_id   : optionnel, limite la recherche à un document
    """
    data = request.get_json(silent=True) or {}
    message = str(data.get("message", "")).strip()
    history = data.get("history") if isinstance(data.get("history"), list) else []
    doc_id = data.get("doc_id") or None

    if not message:
        return jsonify({"error": "Message vide."}), 400
    if len(message) > MAX_CHAT_MESSAGE:
        return jsonify({"error": f"Message trop long ({MAX_CHAT_MESSAGE} caractères maximum)."}), 400

    conn = get_db()
    indexed = conn.execute("SELECT COUNT(*) AS c FROM documents WHERE index_status='indexed'").fetchone()["c"]
    if doc_id:
        doc = conn.execute("SELECT original_name, index_status FROM documents WHERE id=?", (doc_id,)).fetchone()
    conn.close()

    if doc_id:
        if doc is None:
            return jsonify({"error": "Document introuvable."}), 404
        if doc["index_status"] != "indexed":
            return jsonify({"reply": f"« {doc['original_name']} » n'est pas encore indexé. "
                                     "Réessayez dans quelques instants.", "sources": [], "found": False})
    elif indexed == 0:
        return jsonify({"reply": "Aucun document n'est encore indexé. Téléversez un PDF ou un PPTX "
                                 "puis attendez la fin de l'indexation.", "sources": [], "found": False})

    try:
        result = rag.answer(message, history, doc_ids=[doc_id] if doc_id else None)
    except Exception:
        log.exception("Erreur RAG")
        return jsonify({"error": "L'assistant a rencontré une erreur. Consultez les journaux du serveur."}), 500

    return jsonify({
        "reply": result["answer"],
        "sources": result["sources"],
        "found": result["found"],
        "search_query": result["search_query"],
        "warning": "Modèle de langage indisponible : réponse dégradée." if result["error"] else None,
        "timings": result["timings"],
    })


@app.route("/api/rag/status")
@login_required
def rag_status():
    conn = get_db()
    rows = conn.execute("SELECT index_status, COUNT(*) AS c FROM documents GROUP BY index_status").fetchall()
    conn.close()
    try:
        chunks = get_store().count()
    except Exception:
        chunks = None
    return jsonify({
        "llm": get_llm().status(),
        "documents": {(r["index_status"] or "non_indexe"): r["c"] for r in rows},
        "chunks": chunks,
    })


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"message": "Déconnexion réussie."})


@app.route("/api/auth/me")
def me():
    user = current_user()
    if not user:
        return jsonify({"authenticated": False})
    return jsonify({
        "authenticated": True,
        "id": user["id"],
        "username": user["username"],
        "role": user["role"]
    })


@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or request.form
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))

    if len(username) < 3 or len(username) > 50:
        return jsonify({"error": "Le nom d'utilisateur doit contenir 3 à 50 caractères."}), 400
    if len(password) < 6:
        return jsonify({"error": "Le mot de passe doit contenir au moins 6 caractères."}), 400

    conn = get_db()
    try:
        user_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO users (id, username, password_hash, role, created_at) VALUES (?, ?, ?, 'user', ?)",
            (user_id, username, generate_password_hash(password), datetime.now(timezone.utc).isoformat())
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({"error": "Ce nom d'utilisateur existe déjà."}), 409
    conn.close()
    return jsonify({"message": "Compte utilisateur créé."}), 201


@app.route("/api/admin/users", methods=["GET"])
@admin_required
def list_users():
    conn = get_db()
    rows = conn.execute("""
        SELECT u.id, u.username, u.role, u.created_at,
               COUNT(d.id) AS document_count
        FROM users u
        LEFT JOIN documents d ON d.owner_id = u.id
        GROUP BY u.id
        ORDER BY u.created_at DESC
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/admin/users/<user_id>/session", methods=["DELETE"])
@admin_required
def end_user_session(user_id):
    """Invalidate every currently signed-in session belonging to a user."""
    me_user = current_user()
    if me_user["id"] == user_id:
        return jsonify({"error": "Vous ne pouvez pas terminer votre propre session depuis cette action."}), 400

    conn = get_db()
    target = conn.execute("SELECT id, username FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        conn.close()
        return jsonify({"error": "Utilisateur introuvable."}), 404

    conn.execute("UPDATE users SET session_version = session_version + 1 WHERE id=?", (user_id,))
    conn.commit()
    conn.close()
    return jsonify({"message": f"Les sessions de {target['username']} ont été terminées."})


@app.route("/api/admin/users/<user_id>", methods=["DELETE"])
@admin_required
def delete_user(user_id):
    """Delete a user and all documents owned by that user."""
    me_user = current_user()
    if me_user["id"] == user_id:
        return jsonify({"error": "Vous ne pouvez pas supprimer votre propre compte administrateur."}), 400

    conn = get_db()
    target = conn.execute("SELECT id, username, role FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        conn.close()
        return jsonify({"error": "Utilisateur introuvable."}), 404

    # Do not allow the last administrator to be deleted.
    if target["role"] == "admin":
        admin_count = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role='admin'").fetchone()["c"]
        if admin_count <= 1:
            conn.close()
            return jsonify({"error": "Impossible de supprimer le dernier administrateur."}), 400

    docs = conn.execute("SELECT id, stored_name FROM documents WHERE owner_id=?", (user_id,)).fetchall()
    for doc in docs:
        safe_remove_from_index(doc["id"])
        filepath = os.path.join(UPLOAD_FOLDER, doc["stored_name"])
        if os.path.exists(filepath):
            try:
                os.remove(filepath)
            except OSError:
                pass

    conn.execute("DELETE FROM documents WHERE owner_id=?", (user_id,))
    conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    conn.commit()
    conn.close()
    return jsonify({"message": f"Utilisateur {target['username']} et ses documents ont été supprimés."})


@app.route("/api/admin/users/<user_id>/role", methods=["PUT"])
@admin_required
def set_user_role(user_id):
    data = request.get_json(silent=True) or {}
    role = str(data.get("role", "")).lower()
    if role not in {"user", "admin"}:
        return jsonify({"error": "Rôle invalide. Utilisez user ou admin."}), 400

    me_user = current_user()
    if me_user["id"] == user_id and role != "admin":
        return jsonify({"error": "Vous ne pouvez pas retirer vos propres droits administrateur."}), 400

    conn = get_db()
    target = conn.execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        conn.close()
        return jsonify({"error": "Utilisateur introuvable."}), 404

    conn.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
    conn.commit()
    conn.close()
    return jsonify({"message": "Rôle mis à jour."})


@app.route("/api/upload", methods=["POST"])
@login_required
def upload_file():
    user = current_user()
    if "file" not in request.files:
        return jsonify({"error": "Aucun fichier envoyé."}), 400

    file = request.files["file"]
    category = request.form.get("category", "").strip()

    if file.filename == "":
        return jsonify({"error": "Aucun fichier sélectionné."}), 400
    if not allowed_file(file.filename):
        return jsonify({"error": "Seuls les fichiers PDF et PPTX sont acceptés."}), 400

    ext = file_extension(file.filename)
    original_name = display_name(file.filename)
    doc_id = str(uuid.uuid4())
    stored_name = f"{doc_id}.{ext}"
    filepath = os.path.join(UPLOAD_FOLDER, stored_name)
    file.save(filepath)
    if not looks_valid(filepath, ext):
        os.remove(filepath)
        return jsonify({"error": f"Le fichier n'est pas un {ext.upper()} valide."}), 400
    size_bytes = os.path.getsize(filepath)

    conn = get_db()
    conn.execute("""
        INSERT INTO documents
        (id, original_name, stored_name, category, size_bytes, uploaded_at, owner_id, file_type, index_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')
    """, (doc_id, original_name, stored_name, category, size_bytes,
          datetime.now(timezone.utc).isoformat(), user["id"], ext))
    conn.commit()
    conn.close()
    schedule_indexing(doc_id)
    return jsonify({"message": "Fichier téléversé. Indexation en cours…", "id": doc_id}), 201


@app.route("/api/files", methods=["GET"])
@login_required
def list_files():
    user = current_user()
    search = request.args.get("q", "").strip()
    category = request.args.get("category", "").strip()

    query = """
        SELECT d.*, u.username AS owner_username
        FROM documents d
        LEFT JOIN users u ON u.id=d.owner_id
        WHERE 1=1
    """
    params = []
    if search:
        query += " AND d.original_name LIKE ?"
        params.append(f"%{search}%")
    if category:
        query += " AND d.category = ?"
        params.append(category)
    query += " ORDER BY d.uploaded_at DESC"

    conn = get_db()
    rows = conn.execute(query, params).fetchall()
    conn.close()

    return jsonify([{
        "id": row["id"],
        "name": row["original_name"],
        "category": row["category"],
        "size": human_size(row["size_bytes"]),
        "uploaded_at": row["uploaded_at"],
        "owner_id": row["owner_id"],
        "owner_username": row["owner_username"] or "Ancien document",
        "can_delete": user["role"] == "admin" or row["owner_id"] == user["id"],
        "file_type": row["file_type"] or "pdf",
        "index_status": row["index_status"] or "pending",
        "index_error": row["index_error"],
        "chunk_count": row["chunk_count"],
    } for row in rows])


@app.route("/api/categories", methods=["GET"])
@login_required
def list_categories():
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT category FROM documents WHERE category != '' ORDER BY category"
    ).fetchall()
    conn.close()
    return jsonify([row["category"] for row in rows])


@app.route("/api/files/<doc_id>/view")
@login_required
def view_file(doc_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    conn.close()
    if row is None:
        abort(404)
    if (row["file_type"] or "pdf") == "pptx":
        # Les navigateurs n'affichent pas les PPTX : on propose le téléchargement.
        return send_from_directory(
            UPLOAD_FOLDER, row["stored_name"], as_attachment=True, download_name=row["original_name"],
            mimetype="application/vnd.openxmlformats-officedocument.presentationml.presentation")
    return send_from_directory(UPLOAD_FOLDER, row["stored_name"], mimetype="application/pdf")


@app.route("/api/files/<doc_id>/reindex", methods=["POST"])
@login_required
def reindex_file(doc_id):
    user = current_user()
    conn = get_db()
    row = conn.execute("SELECT owner_id FROM documents WHERE id=?", (doc_id,)).fetchone()
    conn.close()
    if row is None:
        return jsonify({"error": "Document introuvable."}), 404
    if user["role"] != "admin" and row["owner_id"] != user["id"]:
        return jsonify({"error": "Vous ne pouvez réindexer que vos propres documents."}), 403
    schedule_indexing(doc_id)
    return jsonify({"message": "Réindexation lancée."}), 202


@app.route("/api/files/<doc_id>", methods=["DELETE"])
@login_required
def delete_file(doc_id):
    user = current_user()
    conn = get_db()
    row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()

    if row is None:
        conn.close()
        return jsonify({"error": "Document introuvable."}), 404

    # Admin: delete anything. User: delete only their own upload.
    if user["role"] != "admin" and row["owner_id"] != user["id"]:
        conn.close()
        return jsonify({"error": "Vous ne pouvez supprimer que vos propres documents."}), 403

    filepath = os.path.join(UPLOAD_FOLDER, row["stored_name"])
    if os.path.exists(filepath):
        os.remove(filepath)
    safe_remove_from_index(doc_id)

    conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))
    conn.commit()
    conn.close()
    return jsonify({"message": "Document supprimé."})


if __name__ == "__main__":
    init_db()
    n = index_pending_documents()
    if n:
        log.info("%d document(s) à indexer en arrière-plan.", n)
    # use_reloader=False : le rechargeur lancerait deux processus, donc deux
    # indexations concurrentes et deux clients ChromaDB sur le même dossier.
    # Le débogueur Werkzeug n'est activé que si FLASK_DEBUG=1 (jamais en réseau ouvert).
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", use_reloader=False,
            host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")),
            threaded=True)
