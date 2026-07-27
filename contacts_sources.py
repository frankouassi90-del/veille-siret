# -*- coding: utf-8 -*-
"""Sources de contact d'un prospect : Google Places et OpenStreetMap.

Ce module ne connaît ni suivi.csv ni les arguments CLI — il expose des
fonctions pures que veille_prospection.py orchestre. L'import est
unidirectionnel : ce module n'importe JAMAIS veille_prospection.

Périmètre volontairement restreint (voir la spec) : seules sont collectées
les coordonnées qu'une entreprise a elle-même publiées comme moyen d'être
contactée. Pas de scraping de réseaux sociaux, pas de donnée personnelle
de dirigeant, pas de coordonnée de tiers.
"""

import re
import unicodedata

FORMES_JURIDIQUES = {"sas", "sasu", "sarl", "eurl", "sci", "snc", "sa", "scop",
                     "eirl", "ei", "selarl", "scm", "gie", "association"}


def normaliser_nom(nom, sep=""):
    """'Ô PTI SNACK (SAS)' -> 'optisnack' : base de comparaison des noms.
    Avec sep='-' : 'pyla-renovation', l'autre convention courante des PME."""
    sans_accent = "".join(c for c in unicodedata.normalize("NFKD", nom or "")
                          if not unicodedata.combining(c))
    mots = [m for m in re.split(r"[^A-Za-z0-9]+", sans_accent.lower())
            if m and m not in FORMES_JURIDIQUES]
    return sep.join(mots)


def normaliser_tel(brut):
    """Numéro français sous la forme '05 56 12 34 56'. '' si non exploitable.

    Même format de sortie que extraire_contacts() dans veille_prospection.py,
    pour que la colonne telephone reste homogène quelle que soit la source."""
    chiffres = re.sub(r"\D", "", brut or "")
    if chiffres.startswith("00"):
        chiffres = chiffres[2:]
    if chiffres.startswith("33"):
        chiffres = "0" + chiffres[2:]
    if len(chiffres) != 10 or chiffres[0] != "0" or chiffres[1] == "0":
        return ""
    return " ".join(re.findall(r"\d{2}", chiffres))


def contact_plausible(adresse_resultat, commune, code_postal):
    """Le résultat trouvé concerne-t-il vraiment ce prospect ?

    Un nom d'enseigne courant remonte souvent un homonyme ailleurs en France.
    On exige que l'adresse renvoyée cite la commune ou le code postal du
    prospect — même principe que site_plausible() pour la repasse web.
    Mieux vaut aucun contact qu'un mauvais numéro."""
    if not adresse_resultat:
        return False
    if code_postal and code_postal in adresse_resultat:
        return True
    ref = normaliser_nom(commune, "-")
    return bool(ref) and len(ref) >= 4 and ref in normaliser_nom(adresse_resultat, "-")


def noms_correspondent(nom_poi, nom_prospect):
    """Le POI OpenStreetMap porte-t-il le nom du prospect ?"""
    a, b = normaliser_nom(nom_poi), normaliser_nom(nom_prospect)
    if len(a) < 3 or len(b) < 3:
        return False
    return a == b or a in b or b in a
