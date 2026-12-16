"""Client Ollama testé contre un faux serveur HTTP local."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from rag.llm import LLMError, OllamaClient


class Handler(BaseHTTPRequestHandler):
    received = []

    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"models": [{"name": "mistral:latest"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.received.append(body)
        if body["model"] != "mistral":
            return self._send(404, {"error": "model not found"})
        self._send(200, {"message": {"role": "assistant", "content": " Réponse [1] "}})


@pytest.fixture(scope="module")
def server():
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_chat(server):
    client = OllamaClient(url=server, model="mistral")
    assert client.chat([{"role": "user", "content": "q"}]) == "Réponse [1]"
    sent = Handler.received[-1]
    assert sent["stream"] is False and sent["options"]["temperature"] <= 0.2


def test_missing_model(server):
    with pytest.raises(LLMError, match="ollama pull"):
        OllamaClient(url=server, model="qwen2.5:7b").chat([{"role": "user", "content": "q"}])


def test_status(server):
    st = OllamaClient(url=server, model="mistral").status()
    assert st["available"] and st["model_ready"]


def test_unreachable():
    client = OllamaClient(url="http://127.0.0.1:9", model="mistral", timeout=2)
    assert client.status()["available"] is False
    with pytest.raises(LLMError):
        client.chat([{"role": "user", "content": "q"}])
