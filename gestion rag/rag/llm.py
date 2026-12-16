"""Client Ollama minimal (Membre 2).

Utilise l'API HTTP locale d'Ollama (/api/chat). Les modèles se téléchargent
avec `ollama pull mistral` ou `ollama pull qwen2.5:7b`.
"""
import requests

from . import config


class LLMError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, url: str = None, model: str = None, timeout: int = None):
        self.url = (url or config.OLLAMA_URL).rstrip("/")
        self.model = model or config.OLLAMA_MODEL
        self.timeout = timeout or config.OLLAMA_TIMEOUT

    def chat(self, messages, model: str = None, temperature: float = None) -> str:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": config.LLM_TEMPERATURE if temperature is None else temperature,
                "num_ctx": config.LLM_NUM_CTX,
            },
        }
        try:
            r = requests.post(f"{self.url}/api/chat", json=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            raise LLMError(f"Ollama injoignable sur {self.url} : {exc}") from exc
        if r.status_code == 404:
            raise LLMError(f"Modèle « {payload['model']} » absent. Lancez : ollama pull {payload['model']}")
        if not r.ok:
            raise LLMError(f"Erreur Ollama {r.status_code} : {r.text[:200]}")
        return r.json().get("message", {}).get("content", "").strip()

    def list_models(self):
        try:
            r = requests.get(f"{self.url}/api/tags", timeout=3)
            r.raise_for_status()
            return [m["name"] for m in r.json().get("models", [])]
        except requests.RequestException:
            return None  # serveur indisponible

    def status(self):
        models = self.list_models()
        if models is None:
            return {"available": False, "model": self.model, "models": []}
        ready = any(m == self.model or m.split(":")[0] == self.model for m in models)
        return {"available": True, "model": self.model, "model_ready": ready, "models": models}


_client = None


def get_llm():
    global _client
    if _client is None:
        _client = OllamaClient()
    return _client


def set_llm(client):
    global _client
    _client = client
