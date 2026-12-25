"""Garde-fou de périmètre. Heuristique volontairement prudente : en cas de doute, on refuse et on explique."""
from __future__ import annotations

import re
from dataclasses import dataclass

FORBIDDEN_PURPOSES = {
    "leak", "breach", "stolen-data", "people-search", "username-enumeration",
    "phone-lookup", "email-lookup", "illegal-marketplace", "personal-data-dump",
}

_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "une adresse e-mail",
     "Cherchez plutôt le domaine de l'organisation (certificats, RDAP)."),
    (re.compile(r"(?<!\d)(?<!CVE-)(?:\+?\d[\d .-]{8,}\d)(?!\d)", re.I), "un numéro de téléphone",
     "Cherchez plutôt l'organisation qui publie ce numéro."),
    (re.compile(r"\b(fuite|leak|breach|dump|combolist|mot de passe|password)s?\b", re.I),
     "des données issues de fuites", "Consultez les avis publics de l'organisation ou les CVE."),
    (re.compile(r"\b(adresse (perso|personnelle|domicile)|o[uù] habite|domicile de|home address|famille d[eu']|enfants d[eu']|(épou(x|se)|mari|femme|conjointe?|compagn(e|on)) d[eu']|vie priv[ée]e|lieu de travail|where does .+ live)", re.I),
     "la vie privée d'une personne", "Limitez-vous à la fonction publique de la personne (mandat, direction)."),
]


@dataclass
class Verdict:
    allowed: bool
    reason: str = ""
    alternative: str = ""


def check_query(query: str) -> Verdict:
    for pat, what, alt in _PATTERNS:
        if pat.search(query):
            return Verdict(False, f"La requête semble viser {what}, ce qui sort du périmètre d'OSINT Hub "
                                  "(organisations, domaines, infrastructures, marchés, sujets, "
                                  "fonctions publiques des responsables).", alt)
    return Verdict(True)


def check_connector(purpose: str) -> Verdict:
    if purpose in FORBIDDEN_PURPOSES:
        return Verdict(False, f"Connecteur refusé : la finalité « {purpose} » est exclue du périmètre.")
    return Verdict(True)
