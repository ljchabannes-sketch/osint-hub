from ..policy import check_connector
from .base import Connector
from .more import Boamp, CompaniesHouse, Edgar, OpenCorporates, Sirene, Wayback
from .sources import CrtSh, Gdelt, Gleif, OpenSanctions, Ted

ALL: list[type[Connector]] = [Gleif, Sirene, OpenSanctions, Ted, Boamp, CrtSh, Wayback, Gdelt,
                              Edgar, CompaniesHouse, OpenCorporates]

for _c in ALL:  # un connecteur hors périmètre ne doit jamais être chargé
    assert check_connector(_c.meta.purpose).allowed, _c.meta.name


def registry(client=None) -> dict[str, Connector]:
    return {c.meta.name: c(client) for c in ALL}
