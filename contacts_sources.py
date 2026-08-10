# -*- coding: utf-8 -*-
"""Sources de contact d'un prospect : HERE (Discover) et OpenStreetMap.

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
import threading
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

FORMES_JURIDIQUES = {"sas", "sasu", "sarl", "eurl", "sci", "snc", "sa", "scop",
                     "eirl", "ei", "selarl", "scm", "gie", "association"}

DELAI_STRICT_MARGE = 5  # s — au-delà du timeout HTTP normal, avant abandon dur


def avec_delai_strict(fonction, delai):
    """Exécute `fonction` (sans argument) dans un thread à part, borné par un
    délai dur et indépendant du socket sous-jacent.

    Après une mise en veille Windows, un urlopen(timeout=N) s'est révélé ne
    pas toujours respecter son propre délai : la lecture restait bloquée des
    heures durant malgré le paramètre (connexion 'Established' mais process
    à l'arrêt, constaté le 2026-08-08). Le seul moyen fiable d'y couper court
    est un délai posé depuis L'EXTÉRIEUR de l'appel : si le thread n'a pas
    terminé à l'échéance, on l'abandonne (il restera bloqué en arrière-plan,
    daemon, sans empêcher la suite ni la fin du process) et on traite l'appel
    comme injoignable — même contrat (None) que les autres pannes réseau de
    ce module.

    Une exception levée par `fonction` (si elle a terminé dans le délai)
    est re-levée ici : le thread ne doit pas transformer un vrai bug en un
    faux timeout silencieux."""
    resultat, erreur = [None], [None]

    def cible():
        try:
            resultat[0] = fonction()
        except BaseException as exc:
            erreur[0] = exc

    thread = threading.Thread(target=cible, daemon=True)
    thread.start()
    thread.join(delai)
    if thread.is_alive():
        return None
    if erreur[0] is not None:
        raise erreur[0]
    return resultat[0]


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
    """Le résultat (POI OpenStreetMap ou fiche HERE) porte-t-il le nom du
    prospect ?"""
    a, b = normaliser_nom(nom_trouve), normaliser_nom(nom_prospect)
    if len(a) < 3 or len(b) < 3:
        return False
    return a == b or a in b or b in a


HERE_URL = "https://discover.search.hereapi.com/v1/discover"
HERE_CLE_PATH = Path(__file__).parent / "here_cle.txt"
HERE_MAX_RESULTATS = 3
HERE_RAYON_BIAIS_M = 2000.0   # biais (paramètre "at"), jamais un filtre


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

    def requete():
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code in (429, 403):
                print(f"  ! HERE HTTP {err.code} — quota atteint ou clé refusée.")
            return None
        except Exception:
            return None

    return avec_delai_strict(requete, timeout + DELAI_STRICT_MARGE)


def chercher_here(nom, commune, code_postal, position, cle):
    """Téléphone/site publiés sur la fiche HERE (Discover) du prospect.

    Même contrat que chercher_osm() : {} si rien d'exploitable, None si
    la source n'a pas répondu. Mêmes deux garde-fous (contact_plausible +
    noms_correspondent) — HERE remonte lui aussi des homonymes hors zone.

    Sans position ni biais approximatif (adresse hors de la BAN, ex. un
    siège à l'étranger), HERE répond 400 (paramètre at/in requis) — sans
    ce garde-fou, ce 400 était pris pour une panne réseau, et la fiche
    retentait indéfiniment sans jamais être marquée évaluée (constaté sur
    une fiche à adresse belge, 2026-08-10)."""
    if not cle or not (nom or "").strip():
        return {}
    if not position:
        return {}
    params = {"q": f"{nom} {commune}".strip(), "limit": HERE_MAX_RESULTATS,
              "lang": "fr", "apiKey": cle}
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


def http_post_form(url, champs, timeout=10):
    """POST form-urlencoded -> dict, ou None si injoignable.

    Signale le code HTTP comme le fait http_post_json : un blocage de
    l'instance (429 quand elle rate-limite, 504 quand elle sature) était
    jusqu'ici indistinguable de « rien trouvé ».

    timeout=10 (au lieu de 30) : les réponses réelles observées tiennent en
    1 à 8 s, succès comme échec HTTP — un plafond de 30 s ne servait qu'à
    allonger l'attente d'un miroir réellement bloqué (jusqu'à 35 s x 4
    miroirs via avec_delai_strict), sans jamais être nécessaire pour un
    miroir qui répond normalement."""
    data = urllib.parse.urlencode(champs).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "User-Agent": "veille-prospection/1.0 (prospection B2B locale)"})

    def requete():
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

    return avec_delai_strict(requete, timeout + DELAI_STRICT_MARGE)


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
    dispense du contrôle de commune appliqué à HERE. Un centroïde de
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
