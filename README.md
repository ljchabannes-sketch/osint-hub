# OSINT Hub

[Français](README.fr.md) · **[Download the latest version](../../releases/latest)** (Linux, Windows, macOS)

A free, local-first desktop and terminal app for open-source investigations into **organisations, public officials, domains, infrastructure, public contracts, events and topics**.

One query searches 25 open data sources at once. Results land on a sourced investigation map, and an optional AI assistant follows the leads and cites where each fact comes from.

![Investigation map](web/map.png)

No account, no telemetry, no subscription. Your index, maps and search log stay on your computer; API keys go in the system keychain. The interface is currently in French.

> OSINT Hub is not for building files on private individuals. Queries about someone's private life, e-mail addresses, phone numbers, usernames or leaked data are refused, with an explanation and an alternative.

## Terminal interface

```bash
osint-hub tui
```

The same app in text mode, driven by single letters: **R** search, **D** cases, **A** assistant, **N** domain lookup, **S** sources, **J** log. It shares its cases, index and rules with the window. `osint-hub search "Airbus"` runs a one-off search.

![Terminal interface](web/terminal.png)
![Search in the terminal](web/terminal-search.png)

## What it does

- **Federated search**: all sources in parallel, results shown as they arrive, deduplicated and ranked by keywords and meaning. Filters by source, type, country, date and reliability; CSV export.
- **Investigation map**: entities are nodes, relations are sourced links. Pivot from any node to parent companies, subsidiaries, contracts, certificates or archives. Export as a standalone HTML report, Markdown or JSON.
- **Automatic exploration**: ask a question and the app searches, sorts the leads, pivots over several levels and writes a summary separating sourced facts, deductions and unknowns.
- **Links across sources**: matches on exact identifiers (LEI, SIREN, ROR, CVE) and on weaker clues that add up. Every link stays "to verify" until you confirm it.
- **Memory and monitoring**: recognises a question you already asked, shows what changed, and can re-run it on a schedule while the app is open.
- **Built-in tools**: earthquakes, fires, air traffic, ships, satellites, domain registration and mail protection, exploited vulnerabilities, weather and more.

![Search](web/search.png)

## Sources

GLEIF, SIRENE, TED, BOAMP, BODACC, Journal officiel des associations, Wikidata, ROR, CORDIS, USAspending, World Bank, Federal Register, ClinicalTrials.gov, data.gouv.fr, Crossref, NVD, crt.sh, Wayback Machine, GDELT and HATVP work without a key. OpenSanctions, SEC EDGAR, Companies House and OpenCorporates need a key or a contact e-mail. Only open, legal sources are used, within their terms and robots.txt.

## People and responsibility

You can look up public officials (elected officials, ministers, executives): offices held (HATVP, Wikidata), French declarations of interests and assets published by HATVP, Wikipedia page, public social media accounts when Wikidata links them to that person, then companies they run in the French register and news, always with the source. Possible namesakes are marked "to verify". Someone with no public role gets no profile, and usernames are never searched across networks.

OSINT Hub helps journalists, researchers and investigators consult open, legal sources. **You alone are responsible for your searches**, for checking results, and for complying with the law, including privacy and data protection law. The software comes with no warranty; to the extent the law allows, its authors are not liable for how it is used. Harassing, stalking or harming anyone is forbidden.

## AI (optional)

Claude (Anthropic key), OpenRouter (free and paid models), Ollama (local, offline) or none. Requests go straight from your computer to the provider you pick, and include your questions, the map content and the results being read.

## Install

| System | File | How |
|---|---|---|
| Debian, Ubuntu | `.deb` | `sudo apt install ./OSINT*.deb`, or the apt repository below |
| Fedora, openSUSE | `.rpm` | `sudo dnf install ./OSINT*.rpm` |
| Any Linux | `.AppImage` | `chmod +x OSINT*.AppImage`, then double-click |
| Linux (Flatpak) | `osint-hub.flatpak` | `flatpak install --user osint-hub.flatpak` |
| Windows | `.msi` or `-setup.exe` | double-click |
| macOS (Apple Silicon) | `.dmg` | drag to Applications |

Debian and Ubuntu (amd64), with automatic updates:

```bash
sudo install -d /etc/apt/keyrings
curl -fsSL https://ljchabannes-sketch.github.io/osint-hub/osint-hub.gpg | sudo tee /etc/apt/keyrings/osint-hub.gpg > /dev/null
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/osint-hub.gpg] https://ljchabannes-sketch.github.io/osint-hub stable main" | sudo tee /etc/apt/sources.list.d/osint-hub.list
sudo apt update && sudo apt install osint-hub
```

Builds are not code-signed yet, so Windows SmartScreen and macOS Gatekeeper show a warning. On Windows and macOS the terminal interface is started from the engine installed next to the app (`osint-hub-sidecar tui`). On first launch a language model (about 220 MB) downloads in the background; the app is usable right away.

## Development

Needs [uv](https://docs.astral.sh/uv/), Node 20+, Rust and the [Tauri system packages](https://tauri.app/start/prerequisites/).

```bash
cd sidecar && uv sync && uv run pytest         # tests, network mocked
uv run osint-hub tui                           # terminal interface
cd ../app && npm install && npm run tauri dev  # desktop app
```

`app/` is the Tauri 2 app (Rust, React, TypeScript); `sidecar/` is the Python engine it talks to over stdio. To add a source, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Support and licence

The project is free. [Donations](.github/FUNDING.yml) are optional and unlock nothing. Licence: AGPL-3.0-or-later.
