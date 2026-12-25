# OSINT Hub

[English](README.md) · **[Télécharger la dernière version](../../releases/latest)** (Linux, Windows, macOS)

![Carte d'enquête](web/map.png)

Application de bureau libre (AGPL-3.0) pour l'enquête en sources ouvertes sur des **organisations, responsables publics, domaines, infrastructures, marchés publics, événements et sujets**.

Locale d'abord : pas de compte, pas de télémétrie, pas d'abonnement. L'index, les cartes, la mémoire et le journal restent sur votre machine ; les clés API sont dans le trousseau du système.

> L'application ne sert pas à constituer des dossiers sur des particuliers. Les recherches visant la vie privée d'une personne, des e-mails, des téléphones, des pseudos ou des fuites de données sont refusées, avec une explication et une alternative. Voir [le périmètre](CLAUDE.md#périmètre-non-négociable).

## Fonctions

**Recherche fédérée.** Une requête interroge toutes les sources en parallèle ; les résultats s'affichent au fil de l'eau, puis sont dédupliqués et classés (BM25 + vecteurs multilingues, fusion RRF). Filtres par source, type, pays, période et fiabilité. Les résultats s'ajoutent d'un coup à la carte ou s'exportent en tableau CSV.

**Carte d'enquête.** Les entités sont des nœuds, les relations des liens sourcés. Clic droit sur un nœud pour pivoter (maison mère, filiales, marchés, certificats, archives…). Recherche dans la carte, filtres par type, rangement automatique, chronologie, annulation (Ctrl+Z) et liste des liens à vérifier, à valider ou rejeter un par un. Export en rapport HTML autonome (lisible hors ligne, imprimable en PDF), en Markdown, ou en JSON réimportable pour partager un dossier. Les dossiers se filtrent, se trient, s'épinglent, se renomment et se dupliquent ; on en supprime un ou plusieurs à la fois, avec une corbeille récupérable pendant 30 jours. Le bouton Sélection choisit plusieurs entités avec un cadre, à retirer ou à copier vers un autre dossier.

**Exploration automatique.** À partir d'une question, l'application cherche, trie les pistes avec l'IA, pivote sur plusieurs niveaux et construit la carte seule. L'IA pose ensuite des hypothèses et choisit elle-même jusqu'à trois séries de recherches complémentaires, puis rédige une synthèse qui distingue faits sourcés, déductions et incertitudes.

**Liens entre sources.** Rapprochement des entités d'une source à l'autre à partir d'identifiants exacts (SIREN, LEI, ROR, CVE…) et d'indices faibles qui se cumulent : dirigeant déclaré en commun, partie d'un marché, terme rare, même date, voisins communs. Lecture des pages web publiques des entités, robots.txt respecté. L'IA vérifie chaque piste, indique sa force (établi, probable, faible) et l'explication banale possible, puis cherche les liens discrets que les règles ont manqués ; elle doit citer un extrait exact des deux entités, contrôlé par l'application. Tous les liens restent « à vérifier » jusqu'à validation.

**Mémoire.** Une question déjà posée est reconnue, même formulée autrement. L'ancienne carte est proposée, les résultats nouveaux sont signalés, et une nouvelle exploration est comparée à la précédente (entités apparues ou disparues).

**Suivi par sujet.** La mémoire est aussi rangée par sujet : « airbus.com est en ligne ? » et « parle-moi d'airbus.com » sont le même sujet. À chaque retour, l'état est revérifié (DNS, adresses IP, ports déjà indexés, page d'accueil ; ou résultats pour un sujet général) et ce qui a changé est signalé, avec toutes les formulations utilisées et un avertissement si le contexte d'enquête a changé.

**Veille.** Une question peut être ré-explorée automatiquement (6 h à 1 mois) ; une alerte signale ce qui a changé. Tourne tant que l'application est ouverte.

**Assistant.** Barre latérale de discussion qui voit la carte ouverte, enquête seule (jusqu'à dix étapes de lecture : recherche, registres liés, pages publiques, analyse de domaine, failles exploitées, indices communs) et propose les actions qui modifient la carte (ajouter, explorer, surveiller) : vous les validez d'un clic. Chaque numéro de source est cliquable, et l'enquête peut être arrêtée à tout moment. Chaque étape s'affiche en direct (outil, sources déjà reçues, durée, réponse qui s'écrit), avec un mode rapide et un mode approfondi. Le dossier ouvert n'est utilisé que si la question le concerne ; son nom est affiché et vous pouvez l'ignorer.

**Interface terminal.** `osint-hub tui` ouvre la même application en mode texte, au clavier : R recherche, D dossiers, A assistant, N nom de domaine, S sources, J journal. Mêmes dossiers, même index et mêmes règles que la fenêtre. `osint-hub search "…"` fait une recherche ponctuelle.

![Interface terminal](web/terminal.png)

**Outils intégrés.** Séismes (USGS), feux (NASA FIRMS), trafic aérien ADS-B (zone, militaires, squawks d'urgence), navires AIS, satellites (CelesTrak), exposition d'une IP ou d'un domaine (DNS, Shodan InternetDB, sans scan), enregistrement de domaine (RDAP), infrastructures OpenStreetMap, lieux Wikipédia, position du soleil et ombres, métadonnées d'image (GPS arrondi au niveau ville), estimation de foule, requêtes de recherche avancée, catastrophes naturelles (GDACS, NASA EONET), opérateur d'une IP ou d'un AS (RIPEstat), protections d'un domaine (SPF, DMARC, DNSSEC…), failles activement exploitées (CISA KEV, EPSS), météo passée (Open-Meteo) et météo spatiale (NOAA). Plus un catalogue d'outils externes ouverts dans le navigateur.

## Sources

| Source | Données | Clé |
|---|---|---|
| GLEIF | Identifiants LEI, maisons mères et filiales | non |
| SIRENE (Annuaire des entreprises) | Sociétés françaises, dirigeants (nom et fonction) | non |
| TED | Marchés publics européens | non |
| BOAMP | Marchés publics français, acheteurs et attributaires | non |
| BODACC | Annonces légales des sociétés françaises (personnes physiques écartées) | non |
| Journal officiel des associations | Associations et fondations françaises | non |
| Wikidata | Organisations, avec LEI, SIREN, site et filiales (personnes écartées) | non |
| ROR | Universités, laboratoires et agences du monde | non |
| CORDIS | Projets de recherche financés par l'UE | non |
| USAspending | Contrats fédéraux américains | non |
| Banque mondiale | Projets de développement financés | non |
| Federal Register | Règles et avis officiels américains | non |
| ClinicalTrials.gov | Essais cliniques et promoteurs | non |
| data.gouv.fr | Jeux de données publics français | non |
| Crossref | Publications scientifiques | non |
| NVD | Vulnérabilités (CVE) | non |
| crt.sh | Certificats et sous-domaines | non |
| Wayback Machine | Archives des sites | non |
| GDELT | Actualité mondiale | non |
| HATVP | Responsables publics français et leurs mandats | non |
| Wikidata (fonctions) | Fonctions occupées par des personnalités publiques | non |
| OpenSanctions | Listes de sanctions | gratuite, non commerciale |
| SEC EDGAR | Sociétés cotées aux États-Unis | e-mail de contact |
| Companies House | Registre britannique | gratuite |
| OpenCorporates | Registres du monde | oui |

## Personnes et responsabilité

Vous pouvez chercher un responsable public (élu, ministre, dirigeant) : mandats et fonctions (HATVP, Wikidata), déclarations d'intérêts et de patrimoine publiées par la HATVP, page Wikipédia, comptes publics sur les réseaux sociaux quand Wikidata les relie à cette personne, puis sociétés dirigées au registre SIRENE et actualités, toujours avec la source. Les homonymes sont signalés comme « à vérifier ». Une personne sans rôle public ne donne pas de fiche, et aucun pseudo n'est cherché sur les réseaux.

OSINT Hub aide les journalistes, chercheurs et enquêteurs à consulter des sources ouvertes et légales. **Vous êtes seul responsable de vos recherches**, de la vérification des résultats et du respect de la loi, notamment sur la vie privée et les données personnelles. Le logiciel est fourni sans garantie ; dans les limites permises par la loi, ses auteurs ne répondent pas de l'usage qui en est fait. Harceler, surveiller ou nuire à une personne est interdit.

## IA

Au choix, dans **IA et clés** : Claude (clé Anthropic), OpenRouter (une clé, modèles gratuits et payants avec leur prix, liste à jour), Ollama (local, hors ligne) ou aucune IA (tri par règles, pas de synthèse). Les appels partent directement de votre machine vers le fournisseur choisi : questions, contenu de la carte et résultats lus lui sont transmis. Avec Ollama, rien de cela n'est envoyé à une IA en ligne.

Les enquêtes autonomes consomment nettement plus de jetons qu'une simple question. Un grand modèle raisonne beaucoup mieux qu'un petit modèle local.

## Installation

Au premier lancement, le modèle de recherche par sens (environ 220 Mo) se télécharge en arrière-plan ; l'application est utilisable tout de suite.

Téléchargez le fichier de votre système dans les [versions publiées](../../releases) :

| Système | Fichier | Installation |
|---|---|---|
| Linux (toutes distributions) | `.AppImage` | `chmod +x OSINT*.AppImage` puis double-clic |
| Linux (Flatpak) | `osint-hub.flatpak` | `flatpak install --user osint-hub.flatpak` |
| Debian, Ubuntu | `.deb` | `sudo apt install ./OSINT*.deb` |
| Windows | `.msi` ou `-setup.exe` | double-clic |
| macOS (Apple Silicon) | `.dmg` | glisser dans Applications |

### Debian, Ubuntu : dépôt apt

Pour installer avec `apt` et recevoir les nouvelles versions avec les mises à jour du système (amd64) :

```bash
sudo install -d /etc/apt/keyrings
curl -fsSL https://ljchabannes-sketch.github.io/osint-hub/osint-hub.gpg | sudo tee /etc/apt/keyrings/osint-hub.gpg > /dev/null
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/osint-hub.gpg] https://ljchabannes-sketch.github.io/osint-hub stable main" | sudo tee /etc/apt/sources.list.d/osint-hub.list
sudo apt update && sudo apt install osint-hub
```

Désinstallation : `sudo apt remove osint-hub && sudo rm /etc/apt/sources.list.d/osint-hub.list /etc/apt/keyrings/osint-hub.gpg`.

### Linux : commande `osint-hub` et logo dans la barre des tâches

Le `.deb` installe déjà la commande `osint-hub` et l'entrée de menu. Avec l'AppImage, ce script fait la même chose pour votre utilisateur, sans `sudo` :

```bash
curl -fsSL https://raw.githubusercontent.com/ljchabannes-sketch/osint-hub/main/scripts/install-linux.sh | sh
```

Le script vérifie l'origine du fichier téléchargé avec GitHub CLI (`gh attestation verify`). Ensuite, lancez `osint-hub` dans un terminal (Flatpak : `flatpak run org.osinthub.app`). Désinstallation : `sh install-linux.sh --uninstall`.

Sous Windows et macOS, l'interface terminal se lance avec le moteur installé à côté de l'application (`osint-hub-sidecar tui`).

Les versions ne sont pas encore signées : Windows SmartScreen et macOS Gatekeeper afficheront un avertissement (macOS : clic droit → Ouvrir).

### Construire soi-même

```bash
cd sidecar && uv run python build_sidecar.py   # moteur autonome (PyInstaller)
cd ../app && npm run tauri build                # paquets du système courant
```

Une étiquette `v*` poussée sur GitHub construit tout automatiquement (`.github/workflows/release.yml`).

### Développement

Prérequis : [uv](https://docs.astral.sh/uv/), Node 20+, Rust, et les [dépendances système de Tauri](https://tauri.app/start/prerequisites/).

```bash
cd sidecar && uv sync && uv run pytest         # tests (réseau simulé)
uv run pytest -m live                          # tests contre les vraies API
uv run osint-hub search "Dassault Aviation"    # recherche en ligne de commande
uv run osint-hub tui                           # interface terminal
cd ../app && npm install && npm run tauri dev  # application de bureau
```

## Architecture

- `app/` : application Tauri 2 (cœur Rust, interface React + TypeScript).
- `sidecar/` : moteur Python lancé par Tauri, dialogue en JSON-RPC sur stdio. Stockage SQLite (FTS5, vecteurs), connecteurs, recherche, garde-fou de périmètre, IA, cartes, mémoire, veille, outils.
- `catalog/tools.yaml` : catalogue d'outils externes.

Ajouter une source : voir [CLAUDE.md](CLAUDE.md#ajouter-un-connecteur).

## Données et confidentialité

Chaque recherche est journalisée localement (quoi, quand, quelles sources). Durée de conservation réglable, export et suppression complète depuis **Journal**. Les requêtes vers les sources sont en lecture seule.

## Soutenir

Le projet est gratuit. Les dons, facultatifs, passent par des liens externes ([.github/FUNDING.yml](.github/FUNDING.yml)) et ne débloquent aucune fonction.

## Licence

AGPL-3.0-or-later.
