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

import json
import os
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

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


def noms_correspondent(nom_trouve, nom_prospect):
    """Le résultat (POI OpenStreetMap ou fiche Places) porte-t-il le nom du
    prospect ?"""
    a, b = normaliser_nom(nom_trouve), normaliser_nom(nom_prospect)
    if len(a) < 3 or len(b) < 3:
        return False
    return a == b or a in b or b in a


PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
PLACES_CLE_PATH = Path(__file__).parent / "google_places_cle.txt"
PLACES_CHAMPS = ("places.nationalPhoneNumber,places.formattedAddress,"
                 "places.websiteUri,places.displayName")
PLACES_RAYON_BIAIS_M = 2000.0   # biais, pas un filtre : Places élargit si besoin
PLACES_MAX_RESULTATS = 3


def charger_cle_places():
    """Clé Google Places : fichier à côté du script, sinon variable d'env.
    Retourne '' si absente — l'appelant se rabat alors sur OSM seul."""
    if PLACES_CLE_PATH.exists():
        try:
            for ligne in PLACES_CLE_PATH.read_text(encoding="utf-8").splitlines():
                ligne = ligne.strip()
                if ligne and not ligne.startswith("#"):
                    return ligne
        except OSError:
            pass
    return os.environ.get("GOOGLE_PLACES_API_KEY", "").strip()


def http_post_json(url, corps, entetes, timeout=10):
    """POST JSON -> dict, ou None si injoignable. Signale un dépassement de quota."""
    data = json.dumps(corps).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=entetes, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        if err.code in (429, 403):
            print(f"  ! Google Places HTTP {err.code} — quota atteint ou clé refusée.")
        return None
    except Exception:
        return None


def nom_affiche_places(lieu):
    """displayName d'un résultat Places (New) : un objet {text, languageCode}."""
    affiche = lieu.get("displayName")
    if isinstance(affiche, dict):
        return affiche.get("text", "")
    return affiche or ""


def chercher_places(nom, commune, code_postal, position, cle):
    """Téléphone publié sur la fiche Google Business du prospect.

    position (lat, lon) sert de biais géographique : sans elle la requête
    reste purement textuelle, plus exposée aux homonymes — d'où le
    garde-fou contact_plausible() appliqué dans tous les cas.

    Deux garde-fous, pas un. Le contrôle géographique seul n'écarte presque
    rien : le locationBias de 2 km a déjà concentré les résultats dans la
    commune, donc ils citent tous la bonne ville. Un prospect sans fiche
    Google ('SARL J. DUPONT') se verrait alors attribuer le téléphone du
    premier commerce bordelais renvoyé. Le nom doit correspondre aussi —
    mieux vaut aucun contact qu'un mauvais numéro.

    Retourne {} si la source a répondu sans rien d'exploitable, None si elle
    n'a pas répondu du tout — l'appelant ne doit pas facturer une tentative
    à la fiche pour une panne de transport."""
    if not cle or not (nom or "").strip():
        return {}
    corps = {"textQuery": f"{nom} {commune}".strip(),
             "maxResultCount": PLACES_MAX_RESULTATS,
             "languageCode": "fr", "regionCode": "FR"}
    if position:
        corps["locationBias"] = {"circle": {
            "center": {"latitude": position[0], "longitude": position[1]},
            "radius": PLACES_RAYON_BIAIS_M}}
    entetes = {"Content-Type": "application/json", "X-Goog-Api-Key": cle,
               "X-Goog-FieldMask": PLACES_CHAMPS}
    data = http_post_json(PLACES_URL, corps, entetes)
    if data is None:
        return None
    for lieu in data.get("places", []):
        if not contact_plausible(lieu.get("formattedAddress", ""), commune, code_postal):
            continue
        if not noms_correspondent(nom_affiche_places(lieu), nom):
            continue
        tel = normaliser_tel(lieu.get("nationalPhoneNumber", ""))
        site = lieu.get("websiteUri") or ""
        if tel or site:
            return {"telephone": tel, "site": site}
    return {}


HERE_URL = "https://discover.search.hereapi.com/v1/discover"
HERE_CLE_PATH = Path(__file__).parent / "here_cle.txt"
HERE_MAX_RESULTATS = 3
HERE_RAYON_BIAIS_M = 2000.0   # biais (paramètre "at"), pas un filtre — même logique que Places


def charger_cle_here():
    """Clé HERE (Freemium, 250 000 transactions/mois gratuites, sans CB) :
    fichier à côté du script, sinon variable d'env. Retourne '' si absente."""
    if HERE_CLE_PATH.exists():
        try:
            for ligne in HERE_CLE_PATH.read_text(encoding="utf-8").splitlines():
                ligne = ligne.strip()
                if ligne and not ligne.startswith("#"):
                    return ligne
        except OSError:
            pass
    return os.environ.get("HERE_API_KEY", "").strip()


def http_get_json(url, params, timeout=10):
    """GET avec paramètres de requête -> dict, ou None si injoignable."""
    req = urllib.request.Request(
        url + "?" + urllib.parse.urlencode(params),
        headers={"User-Agent": "veille-prospection/1.0 (prospection B2B locale)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        if err.code in (429, 403):
            print(f"  ! HERE HTTP {err.code} — quota atteint ou clé refusée.")
        return None
    except Exception:
        return None


def chercher_here(nom, commune, code_postal, position, cle):
    """Téléphone/site publiés sur la fiche HERE (Discover) du prospect.

    Même contrat que chercher_places() : {} si rien d'exploitable, None si
    la source n'a pas répondu. Mêmes deux garde-fous (contact_plausible +
    noms_correspondent) — HERE remonte lui aussi des homonymes hors zone."""
    if not cle or not (nom or "").strip():
        return {}
    params = {"q": f"{nom} {commune}".strip(), "limit": HERE_MAX_RESULTATS,
              "lang": "fr", "apiKey": cle}
    if position:
        params["at"] = f"{position[0]},{position[1]}"
    data = http_get_json(HERE_URL, params)
    if data is None:
        return None
    for lieu in data.get("items", []):
        adresse = (lieu.get("address") or {}).get("label", "")
        if not contact_plausible(adresse, commune, code_postal):
            continue
        if not noms_correspondent(lieu.get("title", ""), nom):
            continue
        tel, site = "", ""
        for contact in lieu.get("contacts", []):
            if not tel:
                for p in contact.get("phone", []):
                    tel = normaliser_tel(p.get("value", ""))
                    if tel:
                        break
            if not site:
                for w in contact.get("www", []):
                    site = w.get("value", "") or site
                    if site:
                        break
        if tel or site:
            return {"telephone": tel, "site": site}
    return {}


OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass.openstreetmap.ru/api/interpreter",
)
OSM_RAYON_M = 500          # rayon autour d'une adresse déjà vérifiée
OSM_MAX_ELEMENTS = 40


def http_post_form(url, champs, timeout=30):
    """POST form-urlencoded -> dict, ou None si injoignable.

    Signale le code HTTP comme le fait http_post_json : un blocage de
    l'instance (429 quand elle rate-limite, 504 quand elle sature) était
    jusqu'ici indistinguable de « rien trouvé »."""
    data = urllib.parse.urlencode(champs).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "User-Agent": "veille-prospection/1.0 (prospection B2B locale)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        if err.code in (429, 504):
            print(f"  ! Overpass HTTP {err.code} sur {url} — instance publique "
                  "saturée ou requêtes trop rapprochées.")
        else:
            print(f"  ! Overpass HTTP {err.code} sur {url}.")
        return None
    except Exception:
        return None


def interroger_overpass(requete):
    """Interroge chaque miroir Overpass à tour de rôle, s'arrête au premier
    qui répond (même vide). Ne retourne None que si TOUS les miroirs sont
    injoignables ou saturés — répartit la charge et évite qu'une seule
    instance publique surchargée (overpass-api.de) fasse passer la voie OSM,
    gratuite, pour indisponible."""
    for url in OVERPASS_URLS:
        data = http_post_form(url, {"data": requete})
        if data is not None:
            return data
    return None


def chercher_osm(nom, position):
    """Téléphone d'un POI OpenStreetMap proche de l'adresse du prospect.

    Exige une position exacte : la recherche par rayon de 500 m autour d'une
    adresse déjà vérifiée sert elle-même de garde-fou anti-homonyme, ce qui
    dispense du contrôle de commune appliqué à Places. Un centroïde de
    commune rendrait ce rayon absurde — l'appelant ne doit donc jamais en
    passer un ici.

    Retourne {} si la source a répondu sans rien d'exploitable, None si elle
    n'a pas répondu du tout — l'appelant ne doit pas facturer une tentative
    à la fiche pour une panne de transport."""
    if not position or not (nom or "").strip():
        return {}
    lat, lon = position
    autour = f"around:{OSM_RAYON_M},{lat},{lon}"
    requete = ("[out:json][timeout:25];("
               f'node({autour})["phone"];'
               f'node({autour})["contact:phone"];'
               f'way({autour})["phone"];'
               f'way({autour})["contact:phone"];'
               f");out tags {OSM_MAX_ELEMENTS};")
    data = interroger_overpass(requete)
    if data is None:
        return None
    for element in data.get("elements", []):
        tags = element.get("tags") or {}
        if not noms_correspondent(tags.get("name", ""), nom):
            continue
        tel = normaliser_tel(tags.get("phone") or tags.get("contact:phone") or "")
        site = tags.get("website") or tags.get("contact:website") or ""
        if tel or site:
            return {"telephone": tel, "site": site}
    return {}
