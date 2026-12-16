"""Indexation en arrière-plan pour ne pas bloquer le téléversement.

Un manuel OpenStax de 500 pages prend plusieurs minutes à vectoriser sur
CPU : l'upload répond tout de suite et l'interface affiche le statut
« indexation… » jusqu'à ce que le document soit prêt.
"""
import logging
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger(__name__)

# Un seul worker : le modèle d'embeddings n'est pas fait pour être appelé en parallèle
# et cela évite de saturer le CPU.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rag-indexer")


def submit(fn, *args, **kwargs):
    def _run():
        try:
            fn(*args, **kwargs)
        except Exception:  # loggué, l'état d'erreur est géré par fn
            log.exception("Échec de la tâche d'indexation")
    return _executor.submit(_run)
