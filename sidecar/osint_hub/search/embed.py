"""Embeddings. `fastembed` (bge-small multilingue) si installé, sinon un embedding par hachage de n-grammes :
moins bon sémantiquement, mais 100 % hors ligne, déterministe et sans téléchargement."""
from __future__ import annotations

import hashlib
import math
import unicodedata

DIM = 384


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


class HashEmbedder:
    name = "hash-ngram"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            v = [0.0] * DIM
            t = f" {_norm(text)} "
            for n in (3, 4):
                for i in range(len(t) - n + 1):
                    h = int.from_bytes(hashlib.blake2b(t[i:i + n].encode(), digest_size=4).digest(), "little")
                    v[h % DIM] += 1.0 if h & 1 << 31 else -1.0
            s = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / s for x in v])
        return out


MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


class FastEmbedder:
    """Modèle multilingue (FR, EN, DE…) exécuté localement via ONNX. Téléchargé une fois (~220 Mo)."""
    name = f"fastembed:{MODEL}"

    def __init__(self, model: str = MODEL, **options):
        import os
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")  # barres illisibles dans un terminal ou un journal
        from fastembed import TextEmbedding

        from ..store import default_db_path
        # par défaut fastembed range le modèle dans /tmp, vidé à chaque redémarrage
        self.model = TextEmbedding(model, cache_dir=str(default_db_path().parent / "models"), **options)

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for v in self.model.embed(texts):
            n = math.sqrt(float((v * v).sum())) or 1.0
            out.append([float(x) / n for x in v])
        return out


def local_embedder() -> FastEmbedder | None:
    """Le modèle s'il est déjà sur cet ordinateur ; None sinon (aucun téléchargement)."""
    try:
        return FastEmbedder(local_files_only=True)
    except Exception:  # noqa: BLE001
        return None


def default_embedder():
    try:
        return FastEmbedder()
    except Exception:  # noqa: BLE001
        return HashEmbedder()


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))
