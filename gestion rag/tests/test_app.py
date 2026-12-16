"""Tests de l'intégration Flask (Membre 3)."""
import io

import pytest

import app as webapp
from rag.store import get_store


@pytest.fixture
def client(tmp_path, monkeypatch, store, fake_llm):
    monkeypatch.setattr(webapp, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(webapp, "UPLOAD_FOLDER", str(tmp_path / "uploads"))
    (tmp_path / "uploads").mkdir()
    # Indexation synchrone pendant les tests.
    monkeypatch.setattr(webapp.indexer, "submit", lambda fn, *a, **k: fn(*a, **k))
    webapp.app.config["TESTING"] = True
    webapp.init_db()
    with webapp.app.test_client() as c:
        yield c


def login(c, username="admin", password="admin123", login_type="admin"):
    r = c.post("/api/auth/login", json={"username": username, "password": password, "login_type": login_type})
    assert r.status_code == 200, r.get_json()


def register_and_login(c, username):
    c.post("/api/auth/register", json={"username": username, "password": "secret1"})
    login(c, username, "secret1", "user")


def upload(c, path, name=None):
    with open(path, "rb") as fh:
        data = {"file": (io.BytesIO(fh.read()), name or path.name), "category": "Démo"}
    return c.post("/api/upload", data=data, content_type="multipart/form-data")


def test_upload_pdf_is_indexed(client, demo_corpus):
    login(client)
    r = upload(client, demo_corpus / "guide_securite_laboratoire.pdf")
    assert r.status_code == 201
    files = client.get("/api/files").get_json()
    assert files[0]["index_status"] == "indexed" and files[0]["chunk_count"] == 3
    assert get_store().count(files[0]["id"]) == 3


def test_upload_pptx_and_download(client, demo_corpus):
    login(client)
    upload(client, demo_corpus / "cours_algorithmes.pptx")
    f = client.get("/api/files").get_json()[0]
    assert f["file_type"] == "pptx" and f["index_status"] == "indexed"
    r = client.get(f"/api/files/{f['id']}/view")
    assert "attachment" in r.headers["Content-Disposition"]


def test_non_ascii_names_are_kept(client, demo_corpus):
    login(client)
    upload(client, demo_corpus / "guide_securite_laboratoire.pdf", name="Procédure sécurité دليل.pdf")
    assert client.get("/api/files").get_json()[0]["name"] == "Procédure sécurité دليل.pdf"


def test_fake_pdf_is_rejected(client, tmp_path):
    login(client)
    fake = tmp_path / "virus.pdf"
    fake.write_bytes(b"MZ\x90\x00 pas un pdf")
    assert upload(client, fake).status_code == 400
    assert client.get("/api/files").get_json() == []


def test_other_extensions_rejected(client, tmp_path):
    login(client)
    f = tmp_path / "a.docx"
    f.write_bytes(b"PK\x03\x04")
    assert upload(client, f).status_code == 400


def test_chat_answers_with_sources(client, demo_corpus):
    login(client)
    upload(client, demo_corpus / "guide_securite_laboratoire.pdf")
    r = client.post("/api/chat", json={"message": "Où sont stockés les produits chimiques ?", "history": []})
    d = r.get_json()
    assert r.status_code == 200 and d["found"]
    assert d["sources"][0]["page"] == 2 and d["sources"][0]["document"] == "guide_securite_laboratoire.pdf"


def test_chat_with_history_and_doc_filter(client, demo_corpus):
    login(client)
    upload(client, demo_corpus / "guide_securite_laboratoire.pdf")
    upload(client, demo_corpus / "cours_algorithmes.pptx")
    algo = next(f for f in client.get("/api/files").get_json() if f["file_type"] == "pptx")
    history = [{"role": "user", "content": "Parle-moi du tri fusion"},
               {"role": "assistant", "content": "C'est un tri diviser pour régner [1]."}]
    d = client.post("/api/chat", json={"message": "Quelle est sa complexité ?", "history": history,
                                       "doc_id": algo["id"]}).get_json()
    assert {s["doc_id"] for s in d["sources"]} == {algo["id"]}


def test_chat_without_documents(client):
    login(client)
    d = client.post("/api/chat", json={"message": "Bonjour"}).get_json()
    assert d["found"] is False and "Aucun document" in d["reply"]


def test_chat_requires_auth(client):
    assert client.post("/api/chat", json={"message": "x"}).status_code == 401


def test_delete_removes_from_index(client, demo_corpus):
    login(client)
    upload(client, demo_corpus / "guide_securite_laboratoire.pdf")
    doc_id = client.get("/api/files").get_json()[0]["id"]
    assert client.delete(f"/api/files/{doc_id}").status_code == 200
    assert get_store().count(doc_id) == 0


def test_user_cannot_delete_or_reindex_others_documents(client, demo_corpus):
    login(client)
    upload(client, demo_corpus / "guide_securite_laboratoire.pdf")
    doc_id = client.get("/api/files").get_json()[0]["id"]
    client.post("/api/auth/logout")
    register_and_login(client, "alice")
    assert client.delete(f"/api/files/{doc_id}").status_code == 403
    assert client.post(f"/api/files/{doc_id}/reindex").status_code == 403
    assert get_store().count(doc_id) == 3


def test_deleting_user_removes_their_documents_from_index(client, demo_corpus):
    register_and_login(client, "bob")
    upload(client, demo_corpus / "guide_securite_laboratoire.pdf")
    doc_id = client.get("/api/files").get_json()[0]["id"]
    bob_id = client.get("/api/auth/me").get_json()["id"]
    client.post("/api/auth/logout")
    login(client)
    assert client.delete(f"/api/admin/users/{bob_id}").status_code == 200
    assert get_store().count(doc_id) == 0


def test_pending_documents_indexed_at_startup(client, demo_corpus):
    """Les documents de l'ancienne version (index_status NULL) sont indexés au démarrage."""
    login(client)
    upload(client, demo_corpus / "guide_securite_laboratoire.pdf")
    doc_id = client.get("/api/files").get_json()[0]["id"]
    get_store().delete_document(doc_id)
    conn = webapp.get_db()
    conn.execute("UPDATE documents SET index_status=NULL, chunk_count=0 WHERE id=?", (doc_id,))
    conn.commit()
    conn.close()
    assert webapp.index_pending_documents() == 1
    assert get_store().count(doc_id) == 3


def test_rag_status(client):
    login(client)
    d = client.get("/api/rag/status").get_json()
    assert d["llm"]["available"] and "chunks" in d
