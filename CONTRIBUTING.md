# Contributing

Issues and pull requests are welcome, in English or French.

## Scope

Open, legal sources only: respect their terms and robots.txt, never bypass a login, paywall or protection. We refuse anything touching leaked or stolen data, people search, username enumeration, or phone and e-mail lookup. The full rules are in [CLAUDE.md](CLAUDE.md).

## Adding a source

1. Subclass `Connector` in `sidecar/osint_hub/connectors/` and fill in `meta` (name, licence, quota, reliability, purpose).
2. Register it in `connectors/__init__.py`.
3. Add a test with a mocked HTTP response.

## Before opening a pull request

```bash
cd sidecar && uv run pytest
cd app && npx tsc --noEmit
```

Never commit an API key or personal data, including in tests and screenshots.
