from ..policy import check_connector
from .base import Connector
from .more import Boamp, CompaniesHouse, Edgar, OpenCorporates, Sirene, Wayback
from .open_data import (Associations, Bodacc, ClinicalTrials, Cordis, Crossref, DataGouv, FederalRegister, Nvd,
                        Ror, UsaSpending, Wikidata, WorldBank)
from .people import Hatvp, PublicFigures
from .sources import CrtSh, Gdelt, Gleif, OpenSanctions, Ted

ALL: list[type[Connector]] = [Gleif, Sirene, OpenSanctions, Ted, Boamp, CrtSh, Wayback, Gdelt,
                              Edgar, CompaniesHouse, OpenCorporates, Wikidata, Bodacc, Associations, Ror, Cordis,
                              UsaSpending, WorldBank, FederalRegister, ClinicalTrials, DataGouv, Crossref, Nvd, Hatvp, PublicFigures]

for _c in ALL:  # un connecteur hors périmètre ne doit jamais être chargé
    assert check_connector(_c.meta.purpose).allowed, _c.meta.name


def registry(client=None) -> dict[str, Connector]:
    return {c.meta.name: c(client) for c in ALL}
