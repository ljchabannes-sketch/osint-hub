# OSINT Hub — guide pour Claude et les contributeurs

Application de bureau open source (AGPL-3.0), locale d'abord, qui centralise des outils OSINT, des bases ouvertes, une recherche fédérée et une couche IA sourcée.

## Architecture

- `app/` : application Tauri 2 (cœur Rust dans `app/src-tauri`, UI React + TypeScript dans `app/src`).
- `sidecar/` : moteur Python lancé par Tauri, dialogue en JSON-RPC sur stdio.
  - `osint_hub/store.py` : SQLite (FTS5 pour BM25, table d'embeddings), journal d'audit, rétention.
  - `osint_hub/connectors/` : un fichier par connecteur, interface `Connector` (`connect`, `search_live`, `sync_incremental`, `get_item`) + métadonnées (licence, quota, fiabilité).
  - `osint_hub/search/` : recherche fédérée en parallèle, déduplication, fusion RRF BM25 + vecteurs.
  - `osint_hub/policy/` : garde-fou de périmètre (voir plus bas). Toute requête passe par lui.
  - `osint_hub/rpc.py` : point d'entrée JSON-RPC.
- `catalog/*.yaml` : catalogue des outils OSINT (phase 2).

## Commandes

```bash
cd sidecar && uv sync && uv run pytest            # tests (réseau simulé)
cd sidecar && uv run pytest -m live              # tests contre les vraies API
cd sidecar && uv run osint-hub search "Airbus"   # recherche en ligne de commande
cd sidecar && uv run osint-hub tui               # interface terminal (Textual, `osint_hub/tui.py`)
cd app && npm install && npm run tauri dev       # application de bureau
```

## Périmètre (non négociable)

- Sources ouvertes et légales uniquement : respect des CGU et du robots.txt, aucun contournement de protection, de paywall ou d'authentification.
- **Refuser** tout connecteur, outil ou PR qui touche à : bases de fuites ou de données volées, marketplaces et forums illégaux, dumps de données personnelles, people-search, énumération de pseudos, recherche par téléphone ou e-mail.
- Entités ciblées : organisations, domaines, infrastructures, événements, marchés, sujets. Pour une personne : uniquement des informations professionnelles publiques liées à une fonction (dirigeant, élu), avec la source citée (`connectors/people.py`). Ses comptes publics sont donnés seulement si une source ouverte (Wikidata) les relie à elle, jamais par recherche de pseudo. Une clause de responsabilité ne change rien à cette règle. Jamais d'adresse, de famille, d'habitudes ou de lieu de travail d'un particulier.
- La géolocalisation d'images s'arrête au niveau pays, région ou ville, et refuse les images de personnes privées, d'enfants ou de contextes domestiques.
- Hors périmètre : l'application et l'IA le disent, expliquent pourquoi et proposent une alternative.
- Chaque recherche est journalisée localement (quoi, quand, sources). Données minimisées, rétention configurable, export et suppression faciles.
- Aucune télémétrie, aucun compte, aucun paiement dans l'application. Les clés API sont dans le trousseau du système, jamais dans le dépôt.
- Dons autorisés, uniquement par des liens externes ouverts dans le navigateur (`app/src/support.ts`, `.github/FUNDING.yml`). Un don ne débloque aucune fonction.
- Les requêtes vers les bases sont en lecture seule ; toute action qui écrit, envoie ou contacte quelqu'un demande une confirmation explicite.
- Outils externes : on les appelle, on ne les copie jamais dans le dépôt.

## Ajouter un connecteur

Sous-classer `Connector` dans `sidecar/osint_hub/connectors/`, remplir `meta` (nom, licence, quota, fiabilité `official|community|unverified`, `purpose`), l'enregistrer dans `connectors/__init__.py`, ajouter un test avec réponse HTTP simulée.
