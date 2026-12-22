"""Tests contre les vraies API : `uv run pytest -m live`."""
import pytest

from osint_hub.connectors.sources import CrtSh, Gdelt, Gleif, Ted

pytestmark = pytest.mark.live


@pytest.mark.parametrize("cls,q", [(Gleif, "airbus"), (Ted, "airbus"), (Gdelt, "airbus"), (CrtSh, "gleif.org")])
async def test_live(cls, q):
    items = await cls().search_live(q, limit=3)
    assert items and all(i.url.startswith("http") for i in items)
