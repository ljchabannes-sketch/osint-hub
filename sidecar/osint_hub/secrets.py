"""Clés API dans le trousseau du système (via le cœur Tauri ou la lib `keyring` si installée).

Jamais de clé en clair sur disque : à défaut de trousseau, seule une variable d'environnement est lue.
"""
from __future__ import annotations

SERVICE = "osint-hub"


def get_secret(name: str) -> str | None:
    try:
        import keyring  # optionnel
    except ImportError:
        return None
    try:
        return keyring.get_password(SERVICE, name)
    except Exception:  # noqa: BLE001  (trousseau indisponible)
        return None


def set_secret(name: str, value: str) -> None:
    import keyring
    keyring.set_password(SERVICE, name, value)
