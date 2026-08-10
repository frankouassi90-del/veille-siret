# -*- coding: utf-8 -*-
"""
Veille prospection quotidienne — nouveaux SIRET (créations BODACC) + qualification.

Pipeline :
  1. COLLECTE   : BODACC (DILA, sans clé) — avis de création, département cible.
  2. ENRICHISSEMENT : API Recherche d'Entreprises (DINUM, sans clé) — NAF, SIRET,
     adresse siège, forme juridique, dirigeants, statut de diffusion.
  3. FILTRAGE   : NAF cibles, entreprises actives, exclusion non-diffusibles (RGPD).
  4. SCORING    : grille 0-100 (fraîcheur, secteur, forme juridique, contactabilité).
  5. EXPORT     : 3 fichiers CSV (ouvrables dans Excel) dans .\exports\ :
       - extraction_brute_[DATE].csv      (tout, même score faible)
       - checklist_prioritaire_[DATE].csv (score >= SCORE_MIN, trié décroissant)
       - statistiques_[DATE].csv

Fichiers d'état (à côté du script) :
  - rattrapage.json : SIREN dont l'enrichissement a échoué (API en retard de 2-3 jours
    sur BODACC) — re-tentés automatiquement à chaque exécution.
  - suivi.csv : mini-CRM. Une ligne par prospect détecté ; la colonne `statut` est à
    éditer dans Excel (a_contacter / vu / relance / client / non_interesse). La
    checklist quotidienne n'affiche que les nouveaux prospects et les fiches
    complétées par le rattrapage — jamais ceux déjà traités.

Usage :
  python veille_prospection.py                    # config par défaut (Gironde, tous NAF)
  python veille_prospection.py --naf 56.10A,56.10C --jours 3
  python veille_prospection.py --dept 33 --score-min 50
  python veille_prospection.py --cessions         # inclure les ventes de fonds de commerce
  python veille_prospection.py --tout             # checklist complète, ignorer le suivi
"""

import argparse
import csv
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from contacts_sources import (HERE_CLE_PATH, charger_cle_here, chercher_here,
                              chercher_osm, normaliser_nom)

BODACC_URL = "https://bodacc-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/annonces-commerciales/records"
RECHERCHE_URL = "https://recherche-entreprises.api.gouv.fr/search"

SIRENE_URL = "https://api.insee.fr/api-sirene/3.11/siret"
SIRENE_CLE_PATH = Path(__file__).parent / "sirene_cle.txt"
BAN_URL = "https://api-adresse.data.gouv.fr/search/"

# Garde-fous de volume — à l'échelle nationale, ~1900 créations/jour toutes activités
BODACC_PLAFOND = 20_000        # avis BODACC max par famille et par exécution
ENRICHISSEMENT_PLAFOND = 1500  # appels max à l'API Recherche d'Entreprises

# Centre par défaut des tournées (place Pey-Berland, Bordeaux)
CENTRE_DEFAUT = (44.8378, -0.5792)
TOURNEE_SEUIL_KM = 8.0   # deux prospects à moins de 8 km = même tournée
MAPS_MAX_ETAPES = 9      # limite pratique des liens d'itinéraire Google Maps

ETAT_PATH = Path(__file__).parent / "etat.json"
RATTRAPAGE_PATH = Path(__file__).parent / "rattrapage.json"
SUIVI_PATH = Path(__file__).parent / "suivi.csv"
RATTRAPAGE_MAX_TENTATIVES = 10
SUIVI_COLS = ["siren", "nom", "commune", "naf", "score", "type_avis",
              "date_detection", "statut", "telephone", "email", "site",
              "derniere_repasse", "notes",
              # Recherche de contact avant visite — ajoutées en fin de liste
              # pour ne pas déplacer les colonnes éditées dans Excel.
              "adresse_siege", "latitude", "longitude",
              "derniere_recherche_contact", "tentatives_contact", "source_contact"]
STATUT_INITIAL = "a_contacter"

# Repasse contacts : une société de moins de 3 semaines n'a en général ni site ni
# fiche en ligne ; entre 3 et 8 semaines, la présence web apparaît.
REPASSE_JOURS_DEFAUT = 21
REPASSE_MAX_DOMAINES = 4      # domaines candidats sondés par prospect
REPASSE_INTERVALLE = 7        # jours avant de re-sonder un prospect déjà repassé

# Recherche de contact avant visite (HERE + OpenStreetMap).
RECHERCHE_CONTACT_COOLDOWN = 5        # jours entre deux tentatives sur une fiche
RECHERCHE_CONTACT_MAX_TENTATIVES = 6  # ~1 mois, puis abandon
RECHERCHE_CONTACT_PLAFOND = 100       # fiches par exécution (défaut du flag)
RECHERCHE_CONTACT_PAUSE = 1.0         # s — Overpass est bénévole et mutualisé
SAUVEGARDE_TOUS_LES = 50              # fiches entre deux écritures de suivi.csv
OSM_DISJONCTEUR_SEUIL = 3    # échecs Overpass consécutifs (tous miroirs) avant pause
OSM_DISJONCTEUR_PAUSE = 300  # s — le temps d'arrêter de retaper 4 miroirs à plat pour rien

# Libellés NAF les plus courants pour la prospection locale (extensible)
NAF_LIB = {
    "56.10A": "Restauration traditionnelle", "56.10B": "Cafétérias, libre-service",
    "56.10C": "Restauration rapide", "56.30Z": "Débits de boissons",
    "10.71C": "Boulangerie-pâtisserie", "10.71D": "Pâtisserie",
    "43.21A": "Électricité (bâtiment)", "43.22A": "Plomberie-chauffage",
    "43.32A": "Menuiserie bois/PVC", "43.34Z": "Peinture-vitrerie",
    "41.20A": "Construction maisons", "62.01Z": "Programmation informatique",
    "62.02A": "Conseil informatique", "96.02A": "Coiffure", "96.02B": "Soins de beauté",
    "47.11B": "Commerce alimentation générale", "47.71Z": "Commerce habillement",
    "49.32Z": "Taxis / VTC", "68.31Z": "Agences immobilières",
    "81.21Z": "Nettoyage de bâtiments", "82.11Z": "Services administratifs",
    # Codes les plus fréquents du flux national (relevé du 2026-07-26)
    "86.90E": "Rééducation, appareillage (kiné, infirmier…)",
    "68.20A": "Location de logements", "68.20B": "Location d'autres biens immobiliers",
    "70.22Z": "Conseil de gestion aux entreprises", "53.20Z": "Courrier et livraison",
    "96.09Z": "Autres services personnels", "47.91A": "Vente à distance généraliste",
    "47.91B": "Vente à distance spécialisée (e-commerce)",
    "81.22Z": "Nettoyage industriel et spécialisé", "43.99C": "Travaux de maçonnerie générale",
    "43.91B": "Couverture, charpente", "43.31Z": "Plâtrerie", "43.33Z": "Revêtement sols et murs",
    "45.20A": "Entretien de véhicules légers", "47.78C": "Commerce de détail spécialisé",
    "55.20Z": "Hébergement touristique", "56.21Z": "Traiteur, services événementiels",
    "59.12Z": "Post-production audiovisuelle", "62.09Z": "Autres services informatiques",
    "63.12Z": "Portails internet", "64.20Z": "Holdings", "69.20Z": "Comptabilité, audit",
    "70.21Z": "Conseil en relations publiques", "71.11Z": "Architecture",
    "73.11Z": "Agences de publicité", "74.10Z": "Design", "74.20Z": "Photographie",
    "78.10Z": "Recrutement", "79.11Z": "Agences de voyage", "85.59A": "Formation continue",
    "85.59B": "Enseignement, soutien scolaire", "86.21Z": "Médecine générale",
    "86.90F": "Activités de santé humaine (autres)", "88.10A": "Aide à domicile",
    "90.03B": "Création artistique", "93.13Z": "Salles de sport / fitness",
    "93.29Z": "Activités récréatives", "95.11Z": "Réparation d'ordinateurs",
    "96.02A": "Coiffure", "97.00Z": "Emploi de personnel domestique",
    "52.24B": "Manutention non portuaire", "10.71D": "Pâtisserie (fabrication)",
    "46.19B": "Intermédiaires du commerce", "47.19B": "Commerce de détail non spécialisé",
    "01.61Z": "Services d'appui aux cultures", "38.11Z": "Collecte de déchets",
}


def http_json(url, retries=3):
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "veille-prospection/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            if i == retries - 1:
                print(f"  ! Échec requête ({e}) : {url[:120]}")
                return None
            time.sleep(1 + i)


def normaliser_depts(valeur):
    """'33' | '33,24,40' | 'FR' (ou vide) -> liste de départements, [] = France entière."""
    if not valeur or valeur.strip().upper() in ("FR", "FRANCE", "TOUT", "*"):
        return []
    return [d.strip() for d in valeur.split(",") if d.strip()]


def collecte_bodacc(depts, date_min, famille="creation", plafond=BODACC_PLAFOND):
    """Avis BODACC (creation ou vente) depuis date_min. depts vide = France entière.

    À l'échelle nationale le volume est élevé (~1500 créations/jour) : le plafond évite
    une collecte interminable. BODACC ne portant pas le code NAF, il n'est pas filtrable
    par secteur en amont — c'est Sirene qui assure l'exhaustivité sectorielle."""
    annonces, offset = [], 0
    where = f'familleavis="{famille}" AND dateparution>="{date_min}"'
    if depts:
        cible = " OR ".join(f'numerodepartement="{d}"' for d in depts)
        where += f" AND ({cible})"
    total = None
    while True:
        params = urllib.parse.urlencode({
            "where": where, "order_by": "dateparution DESC",
            "limit": 100, "offset": offset,
        })
        data = http_json(f"{BODACC_URL}?{params}")
        if not data:
            break
        if total is None:
            total = data.get("total_count", 0)
            if total > plafond:
                print(f"      ! {total} avis '{famille}' disponibles, plafond à {plafond}. "
                      "Réduis --jours, cible des départements, ou relève --max-bodacc.")
        annonces.extend(data.get("results", []))
        offset += 100
        if offset >= (total or 0) or offset >= plafond:
            break
        if offset % 1000 == 0:
            print(f"      ... {offset}/{min(total or 0, plafond)} avis {famille}")
    return annonces


def parse_annonce(a):
    """Extrait SIREN, dirigeant, activité déclarée, adresse d'un avis BODACC."""
    siren = ""
    for r in a.get("registre") or []:
        digits = re.sub(r"\D", "", r)
        if len(digits) == 9:
            siren = digits
            break
    dirigeant, nom_commercial, activite, adresse = "", "", "", ""
    try:
        p = json.loads(a.get("listepersonnes") or "{}").get("personne")
        if isinstance(p, list):
            p = p[0]
        if p:
            if p.get("typePersonne") == "pp":
                dirigeant = f"{p.get('prenom', '')} {p.get('nom', '')}".strip()
            else:
                dirigeant = (p.get("administration") or "")[:120]
            nom_commercial = p.get("nomCommercial") or p.get("denomination") or ""
    except (json.JSONDecodeError, AttributeError):
        pass
    try:
        e = json.loads(a.get("listeetablissements") or "{}").get("etablissement")
        if isinstance(e, list):
            e = e[0]
        if e:
            activite = (e.get("activite") or "")[:150]
            ad = e.get("adresse") or {}
            adresse = " ".join(str(ad.get(k) or "") for k in
                               ("numeroVoie", "typeVoie", "nomVoie", "codePostal", "ville")).strip()
    except (json.JSONDecodeError, AttributeError):
        pass
    date_immat = ""
    try:
        date_immat = (json.loads(a.get("acte") or "{}") or {}).get("dateImmatriculation", "")
    except json.JSONDecodeError:
        pass
    return {
        "siren": siren,
        "type_avis": "cession" if a.get("familleavis") == "vente" else "création",
        "nom": a.get("commercant") or nom_commercial,
        "nom_commercial": nom_commercial,
        "dirigeant": dirigeant,
        "activite_declaree": activite,
        "adresse_bodacc": adresse or f"{a.get('cp', '')} {a.get('ville', '')}".strip(),
        "date_immatriculation": date_immat,
        "date_parution": a.get("dateparution", ""),
        "tribunal": a.get("tribunal", ""),
        "url_bodacc": a.get("url_complete", ""),
    }


def charger_cle_sirene():
    """Clé API Sirene : variable d'env SIRENE_API_KEY, sinon 1re ligne utile de
    sirene_cle.txt (les lignes vides et commençant par # sont ignorées)."""
    cle = os.environ.get("SIRENE_API_KEY", "").strip()
    if not cle and SIRENE_CLE_PATH.exists():
        for ligne in SIRENE_CLE_PATH.read_text(encoding="utf-8-sig").splitlines():
            ligne = ligne.strip()
            if ligne and not ligne.startswith("#"):
                cle = ligne
                break
    return cle


def parse_etablissement_sirene(e):
    """Convertit un établissement de l'API Sirene au format du pipeline."""
    ul = e.get("uniteLegale") or {}
    periode = (e.get("periodesEtablissement") or [{}])[0]
    ad = e.get("adresseEtablissement") or {}
    est_ei = str(ul.get("categorieJuridiqueUniteLegale", "")) == "1000"
    # Un SIREN antérieur = groupe existant qui ouvre un point de vente, pas une
    # immatriculation nouvelle (ex. Lagardère, SIREN de 1981, établissement de 2026).
    date_etab = e.get("dateCreationEtablissement", "")
    date_ul = ul.get("dateCreationUniteLegale", "")
    nouvelle_entreprise = bool(date_ul) and date_ul == date_etab
    # Le dossier est traité avant la prise d'effet : une création à venir est déjà
    # visible. Détecter un commerce avant son ouverture est le meilleur timing commercial.
    jours_avant = ""
    try:
        delta = (date.fromisoformat(date_etab) - date.today()).days
        jours_avant = delta if delta > 0 else ""
    except ValueError:
        pass
    nom_pp = f"{ul.get('prenom1UniteLegale') or ''} {ul.get('nomUniteLegale') or ''}".strip()
    adresse = " ".join(str(ad.get(k) or "") for k in
                       ("numeroVoieEtablissement", "typeVoieEtablissement",
                        "libelleVoieEtablissement", "codePostalEtablissement",
                        "libelleCommuneEtablissement")).strip()
    return {
        "siren": e.get("siren", ""),
        "siret": e.get("siret", ""),
        "type_avis": "création (Sirene)" if nouvelle_entreprise else "nouvel établissement",
        "type_creation": "entreprise" if nouvelle_entreprise else "établissement",
        "date_creation_siren": date_ul,
        "jours_avant_ouverture": jours_avant,
        "date_traitement": (ul.get("dateDernierTraitementUniteLegale") or "")[:19],
        "nom": ul.get("denominationUniteLegale") or nom_pp,
        "nom_commercial": periode.get("enseigne1Etablissement")
                          or periode.get("denominationUsuelleEtablissement") or "",
        "dirigeant": nom_pp if est_ei else "",
        "activite_declaree": "",
        "adresse_bodacc": "",
        "adresse_siege": adresse,
        "commune": ad.get("libelleCommuneEtablissement") or "",
        "code_postal": ad.get("codePostalEtablissement") or "",
        "naf": periode.get("activitePrincipaleEtablissement")
               or ul.get("activitePrincipaleUniteLegale") or "",
        "est_ei": est_ei,
        "etat": periode.get("etatAdministratifEtablissement", ""),
        "statut_diffusion": e.get("statutDiffusionEtablissement")
                            or ul.get("statutDiffusionUniteLegale") or "O",
        "date_creation": e.get("dateCreationEtablissement", ""),
        "date_immatriculation": "",
        "date_parution": "",
        "url_bodacc": "",
        "annuaire_url": f"https://annuaire-entreprises.data.gouv.fr/entreprise/{e.get('siren', '')}",
        "_sirene": True,
    }


def requete_sirene(depts, date_min, naf_cibles, entreprises_seules=False,
                   depuis_traitement="", horizon=0):
    """Construit la requête Sirene. Les filtres secteur et zone sont poussés côté API :
    à l'échelle nationale, la restauration passe ainsi de ~17 000 à ~260 résultats/semaine.

    Deux subtilités de l'API Sirene :
    - activitePrincipaleEtablissement est une variable historisée : elle DOIT être
      encapsulée dans periode(...), sinon l'API renvoie 400.
    - dateDernierTraitementUniteLegale horodate le dernier mouvement de la fiche. C'est
      la borne des collectes incrémentales : elle capte tout ce qui a bougé depuis la
      dernière exécution, y compris une création ancienne publiée tardivement — qu'une
      simple fenêtre glissante sur la date de création laisserait passer."""
    date_max = (date.today() + timedelta(days=horizon)).isoformat()
    q = f"dateCreationEtablissement:[{date_min} TO {date_max}]"
    if entreprises_seules:
        # SIREN créé le même jour que l'établissement = immatriculation nouvelle
        q += f" AND dateCreationUniteLegale:[{date_min} TO {date_max}]"
    if depuis_traitement:
        maintenant = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        q += f" AND dateDernierTraitementUniteLegale:[{depuis_traitement} TO {maintenant}]"
    if depts:
        zones = " OR ".join(f"codePostalEtablissement:{d}*" for d in depts)
        q += f" AND ({zones})"
    if naf_cibles:
        secteurs = " OR ".join(f'activitePrincipaleEtablissement:"{n}"'
                               for n in sorted(naf_cibles))
        q += f" AND periode({secteurs})"
    return q


def collecte_sirene(depts, date_min, cle, naf_cibles=None, entreprises_seules=False,
                    depuis_traitement="", horizon=0):
    """Tous les établissements créés depuis date_min — y compris les micro-entrepreneurs
    hors RCS que BODACC ne voit pas. depts vide = France entière.
    Clé gratuite : portail-api.insee.fr"""
    prospects, curseur, pages = [], "*", 0
    q = requete_sirene(depts, date_min, naf_cibles, entreprises_seules,
                       depuis_traitement, horizon)
    while True:
        params = urllib.parse.urlencode({"q": q, "nombre": 1000, "curseur": curseur})
        req = urllib.request.Request(
            f"{SIRENE_URL}?{params}",
            headers={"X-INSEE-Api-Key-Integration": cle, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code == 404:  # aucun résultat sur la période
                break
            print(f"  ! API Sirene HTTP {err.code} — clé invalide ou quota atteint ? Source ignorée.")
            break
        except Exception as err:
            print(f"  ! API Sirene injoignable ({err}) — source ignorée.")
            break
        entete = data.get("header") or {}
        if pages == 0 and entete.get("total"):
            print(f"      {entete['total']} établissement(s) à récupérer "
                  f"({math.ceil(entete['total'] / 1000)} page(s))...")
        for etab in data.get("etablissements", []):
            prospects.append(parse_etablissement_sirene(etab))
        pages += 1
        suivant = entete.get("curseurSuivant", "")
        if not suivant or suivant == curseur:
            break
        curseur = suivant
        if pages % 5 == 0:
            print(f"      ... {len(prospects)} établissements Sirene")
        time.sleep(2)  # quota public : 30 requêtes/minute
    return prospects


def enrichir(siren):
    """Croise le SIREN avec l'API Recherche d'Entreprises (NAF, SIRET, dirigeants...)."""
    params = urllib.parse.urlencode({"q": siren, "page": 1, "per_page": 1})
    data = http_json(f"{RECHERCHE_URL}?{params}")
    if not data or not data.get("results"):
        return {}
    r = data["results"][0]
    if r.get("siren") != siren:
        return {}
    siege = r.get("siege") or {}
    dirigeants = []
    for d in r.get("dirigeants") or []:
        if d.get("type_dirigeant") == "personne physique":
            dirigeants.append(f"{d.get('prenoms', '')} {d.get('nom', '')}".strip()
                              + (f" ({d.get('qualite')})" if d.get("qualite") else ""))
        elif d.get("denomination"):
            dirigeants.append(d["denomination"])
    return {
        "siret": siege.get("siret", ""),
        "naf": r.get("activite_principale", ""),
        "adresse_siege": siege.get("adresse", ""),
        "latitude": siege.get("latitude") or "",
        "longitude": siege.get("longitude") or "",
        "code_postal": siege.get("code_postal", ""),
        "commune": siege.get("libelle_commune", ""),
        "nature_juridique": r.get("nature_juridique", ""),
        "est_ei": r.get("est_entrepreneur_individuel", False),
        "etat": r.get("etat_administratif", ""),
        "statut_diffusion": r.get("statut_diffusion", "O"),
        "date_creation": r.get("date_creation", ""),
        "dirigeants_rne": " | ".join(dirigeants[:3]),
        "annuaire_url": f"https://annuaire-entreprises.data.gouv.fr/entreprise/{siren}",
    }


def distance_km(lat1, lon1, lat2, lon2):
    """Distance à vol d'oiseau entre deux points GPS (formule de haversine)."""
    r = 6371.0
    d_lat, d_lon = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = (math.sin(d_lat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lon / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def geocoder_detail(adresse):
    """Adresse -> (lat, lon, type, score) via la Base Adresse Nationale.

    `type` est la précision annoncée par la BAN : 'housenumber' (numéro exact),
    'street' (voie), 'locality' (lieu-dit) ou 'municipality' (centroïde de
    commune, souvent la mairie). `score` va de 0 à 1.

    La BAN répond presque toujours quelque chose, même à une adresse fausse :
    c'est pour ça que la précision doit remonter jusqu'à l'appelant.
    Retourne None si elle ne renvoie rien d'exploitable."""
    if not adresse or not adresse.strip():
        return None
    params = urllib.parse.urlencode({"q": adresse.strip(), "limit": 1})
    data = http_json(f"{BAN_URL}?{params}")
    for f in (data or {}).get("features", []):
        coords = (f.get("geometry") or {}).get("coordinates") or []
        if len(coords) == 2:
            props = f.get("properties") or {}
            try:
                score = float(props.get("score") or 0)
            except (TypeError, ValueError):
                score = 0.0
            # BAN renvoie [lon, lat]
            return coords[1], coords[0], (props.get("type") or ""), score
    return None


def geocoder(adresse):
    """Adresse -> (lat, lon) via la Base Adresse Nationale (gratuite, sans clé).

    Renvoie le meilleur point quelle que soit sa précision : un centroïde de
    commune convient à ses appelants (resoudre_centre et le géocodage du mode
    terrain) qui n'en tirent que des distances. Pour une position de local,
    utiliser geocoder_local()."""
    detail = geocoder_detail(adresse)
    return (detail[0], detail[1]) if detail else None


# Précision minimale pour dire « c'est la position du local » plutôt que
# « c'est quelque part dans cette commune ». Constaté en direct sur la BAN :
#   'LE BOURG 33540 SAUVETERRE DE GUYENNE'    -> municipality, score 0.64
#   'ZZZZ RUE QUI NEXISTE PAS 33000 BORDEAUX' -> street, score 0.46,
#                                                label 'Rue Paul Louis Lande'
# Le premier est un centroïde, le second une rue sans rapport : ni l'un ni
# l'autre ne doit devenir latitude/longitude d'une fiche.
BAN_TYPES_LOCAL = ("housenumber", "street")
BAN_SCORE_MIN_LOCAL = 0.6


def geocoder_local(adresse):
    """Adresse -> ((lat, lon), precis) : `precis` dit si c'est bien un local.

    precis=True  : position exploitable comme adresse du commerce (rayon OSM).
    precis=False : point approximatif, bon tout au plus comme biais de
                   recherche — jamais à persister dans latitude/longitude.
    Retourne (None, False) si la BAN ne répond rien."""
    detail = geocoder_detail(adresse)
    if not detail:
        return None, False
    lat, lon, type_ban, score = detail
    precis = type_ban in BAN_TYPES_LOCAL and score >= BAN_SCORE_MIN_LOCAL
    return (lat, lon), precis


def geocoder_suivi(candidats, pause=0.1):
    """Renseigne latitude/longitude des fiches de suivi qui n'en ont pas.

    Nécessaire avant toute recherche de contact sur un backlog : une collecte
    lancée hors mode terrain (ni --rayon ni --centre) n'appelle jamais
    geocoder(), et --max-enrichissement 0 supprime l'autre source de
    coordonnées. Les 3 910 fiches d'archives du 2026-07-27 sont dans ce cas.

    Seule une position de local est persistée : latitude/longitude signifient
    toujours 'position du local'. Tout point approximatif — centroïde de
    commune, ou voie remontée faute de mieux par la BAN sur une adresse
    illisible — est conservé en mémoire sous _biais_approx pour le seul
    biais de recherche HERE, jamais écrit dans suivi.csv (une exécution
    ultérieure le prendrait pour une position exacte et le passerait au rayon
    OSM de 500 m, qui chercherait alors autour de la mairie ou d'une rue sans
    rapport).

    Retourne le nombre de fiches géocodées précisément."""
    geocodes = 0
    for ligne in candidats:
        if position(ligne):
            continue
        approx = None
        adresse = (ligne.get("adresse_siege") or "").strip()
        if adresse:
            point, precis = geocoder_local(adresse)
            time.sleep(pause)
            if precis:
                ligne["latitude"], ligne["longitude"] = point
                geocodes += 1
                continue
            approx = point  # la BAN a répondu, mais pas une position de local
        commune = (ligne.get("commune") or "").strip()
        if approx is None and commune:
            approx = geocoder(commune)
            time.sleep(pause)
        if approx:
            ligne["_biais_approx"] = approx
    return geocodes


def resoudre_centre(valeur):
    """--centre accepte 'lat,lon' ou un nom de lieu ('Bordeaux', '33000 Libourne')."""
    if not valeur:
        return CENTRE_DEFAUT, "Bordeaux (défaut)"
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", valeur)
    if m:
        return (float(m.group(1)), float(m.group(2))), valeur.strip()
    point = geocoder(valeur)
    if point:
        return point, valeur.strip()
    print(f"  ! Centre '{valeur}' introuvable — repli sur Bordeaux.")
    return CENTRE_DEFAUT, "Bordeaux (repli)"


def position(p):
    """Coordonnées d'un prospect, sous forme (lat, lon) ou None."""
    try:
        lat, lon = float(p.get("latitude")), float(p.get("longitude"))
    except (TypeError, ValueError):
        return None
    return (lat, lon) if (lat or lon) else None


def commune_de(p):
    """Commune du prospect ; à défaut, déduite de la fin de l'adresse ('33000 BORDEAUX')."""
    if p.get("commune"):
        return p["commune"]
    for champ in ("adresse_siege", "adresse_bodacc"):
        m = re.search(r"\b\d{5}\s+(.+?)\s*$", p.get(champ) or "")
        if m:
            return m.group(1)
    return "?"


def cap_cardinal(centre, point):
    """Direction du prospect vu du centre : Nord, Sud-Est, etc."""
    d_lat = point[0] - centre[0]
    d_lon = (point[1] - centre[1]) * math.cos(math.radians(centre[0]))
    if abs(d_lat) < 0.01 and abs(d_lon) < 0.01:
        return "Centre"
    angle = (math.degrees(math.atan2(d_lon, d_lat)) + 360) % 360
    return ["Nord", "Nord-Est", "Est", "Sud-Est",
            "Sud", "Sud-Ouest", "Ouest", "Nord-Ouest"][int((angle + 22.5) % 360 // 45)]


def departement_de(p):
    """Département depuis le code postal (Corse et DOM inclus)."""
    cp = (p.get("code_postal") or "").strip()
    if not cp:
        for champ in ("adresse_siege", "adresse_bodacc"):
            m = re.search(r"\b(\d{5})\b", p.get(champ) or "")
            if m:
                cp = m.group(1)
                break
    if len(cp) != 5:
        return ""
    if cp.startswith("97") or cp.startswith("98"):
        return cp[:3]
    if cp.startswith("20"):
        return "2A" if cp < "20200" else "2B"
    return cp[:2]


def grouper_par_departement(prospects):
    """Regroupement par département : la maille utile en national, là où un clustering
    par distance produirait des centaines de groupes d'un seul arrêt."""
    groupes = {}
    for p in prospects:
        dept = departement_de(p) or "??"
        groupes.setdefault(dept, []).append(p)
    for dept, groupe in groupes.items():
        communes = Counter(commune_de(p) for p in groupe)
        nom = f"Dépt {dept} — {communes.most_common(1)[0][0].title()}"
        if len(communes) > 1:
            nom += f" (+{len(communes) - 1})"
        groupe.sort(key=lambda p: -p["score"])
        for p in groupe:
            p["tournee"] = nom
    return [(nom, g) for nom, g in
            sorted(((g[0]["tournee"], g) for g in groupes.values()),
                   key=lambda kv: (-len(kv[1]), kv[0]))]


def grouper_tournees(prospects, centre, seuil_km):
    """Regroupe les prospects géolocalisés proches entre eux en tournées.

    Glouton : on part du prospect au meilleur score, on agrège tout ce qui est à
    moins de `seuil_km`, on recommence. Chaque tournée est nommée par sa direction
    depuis le centre et sa commune principale."""
    restants = [p for p in prospects if position(p)]
    restants.sort(key=lambda p: p["score"], reverse=True)
    tournees = []
    while restants:
        pivot = restants.pop(0)
        groupe, autres = [pivot], []
        for p in restants:
            if distance_km(*position(pivot), *position(p)) <= seuil_km:
                groupe.append(p)
            else:
                autres.append(p)
        restants = autres
        communes = Counter(commune_de(p) for p in groupe)
        nom = f"{cap_cardinal(centre, position(pivot))} — {communes.most_common(1)[0][0].title()}"
        if len(communes) > 1:
            nom += f" (+{len(communes) - 1})"
        groupe.sort(key=lambda p: p.get("distance_km") or 0)
        for p in groupe:
            p["tournee"] = nom
        tournees.append((nom, groupe))
    for p in prospects:
        p.setdefault("tournee", "Non géolocalisé")
    return tournees


def lien_itineraire(centre, groupe):
    """Lien Google Maps multi-étapes : départ du centre, passage par chaque prospect."""
    etapes = [f"{position(p)[0]:.6f},{position(p)[1]:.6f}" for p in groupe][:MAPS_MAX_ETAPES]
    if not etapes:
        return ""
    params = {"api": "1", "origin": f"{centre[0]:.6f},{centre[1]:.6f}",
              "destination": etapes[-1], "travelmode": "driving"}
    if len(etapes) > 1:
        params["waypoints"] = "|".join(etapes[:-1])
    return "https://www.google.com/maps/dir/?" + urllib.parse.urlencode(params)


def cle_sirene_presente():
    return bool(charger_cle_sirene())


def charger_etat():
    """Horodatage de la dernière collecte réussie, pour les requêtes incrémentales."""
    if not ETAT_PATH.exists():
        return {}
    try:
        return json.loads(ETAT_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def sauver_etat(etat):
    try:
        ETAT_PATH.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as e:
        print(f"  ! état non sauvegardé ({e}) : la prochaine collecte repartira de --jours.")


def charger_rattrapage():
    """SIREN en attente d'enrichissement (l'API a 2-3 jours de retard sur BODACC)."""
    if not RATTRAPAGE_PATH.exists():
        return {}
    try:
        return json.loads(RATTRAPAGE_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def sauver_rattrapage(rattrapage):
    RATTRAPAGE_PATH.write_text(
        json.dumps(rattrapage, ensure_ascii=False, indent=1), encoding="utf-8")


def charger_suivi():
    """suivi.csv -> dict siren -> ligne. Les statuts édités dans Excel sont préservés.
    Retourne None si le fichier existe mais est illisible (pour ne pas l'écraser)."""
    if not SUIVI_PATH.exists():
        return {}
    suivi = {}
    try:
        with open(SUIVI_PATH, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f, delimiter=";"):
                if row.get("siren"):
                    suivi[row["siren"]] = row
    except OSError as e:
        print(f"  ! suivi.csv illisible ({e}) — suivi désactivé pour cette exécution.")
        return None
    return suivi


def purger_suivi(suivi, jours):
    """Retire les prospects anciens jamais traités. À l'échelle nationale le suivi
    grossit de ~1500 lignes/jour ; sans purge il devient inexploitable.
    Tout ce que tu as annoté (statut != a_contacter) est conservé indéfiniment."""
    if jours <= 0:
        return 0
    limite = date.today() - timedelta(days=jours)
    a_retirer = []
    for siren, ligne in suivi.items():
        if (ligne.get("statut") or STATUT_INITIAL) != STATUT_INITIAL:
            continue  # ligne travaillée : on n'y touche pas
        if ligne.get("telephone") or ligne.get("email"):
            continue  # contact acquis : trop précieux pour être jeté
        try:
            if date.fromisoformat(ligne.get("date_detection", "")) < limite:
                a_retirer.append(siren)
        except ValueError:
            continue
    for siren in a_retirer:
        del suivi[siren]
    return len(a_retirer)


def completer_fiche_suivi(existant, p):
    """Complète une fiche de suivi déjà existante avec l'adresse et les coordonnées
    du prospect repassé, sans jamais écraser une valeur déjà présente. Sert à
    rétro-remplir les fiches créées avant l'ajout de ces colonnes : dès qu'on
    repasse sur le prospect, elles se complètent progressivement. Ne touche à rien
    d'autre qu'à ces 3 champs (ni statut, ni naf, ni commune)."""
    for champ in ("adresse_siege", "latitude", "longitude"):
        valeur = p.get(champ) or (p.get("adresse_bodacc", "")
                                  if champ == "adresse_siege" else "")
        if valeur and not existant.get(champ):
            existant[champ] = valeur


def sauver_suivi(suivi):
    try:
        with open(SUIVI_PATH, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=SUIVI_COLS, delimiter=";", extrasaction="ignore")
            w.writeheader()
            for row in sorted(suivi.values(), key=lambda r: r.get("date_detection", ""), reverse=True):
                w.writerow({c: row.get(c, "") for c in SUIVI_COLS})
    except PermissionError:
        print("  ! suivi.csv est ouvert dans Excel/LibreOffice — ferme-le puis relance "
              "pour mettre à jour le suivi (les exports du jour ne sont pas affectés).")


RE_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
RE_TEL = re.compile(r"(?:(?:\+|00)33[\s.\-]?(?:\(0\)[\s.\-]?)?|0)[1-9](?:[\s.\-]?\d{2}){4}")
RE_BALISE = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.S | re.I)
EMAIL_BRUIT = ("sentry", "wixpress", "example.", "@2x", "@3x", "sentry.io",
               "godaddy", "wordpress", ".png", ".jpg", ".jpeg", ".gif", ".webp",
               "votre@", "nom@", "email@", "adresse@")


def http_texte(url, taille_max=250_000):
    """Récupère le HTML d'une page. None si injoignable (site inexistant, timeout...)."""
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "veille-prospection/1.0 (prospection B2B locale)",
            "Accept": "text/html,application/xhtml+xml"})
        with urllib.request.urlopen(req, timeout=8) as r:
            ctype = r.headers.get("Content-Type", "")
            if "html" not in ctype and "text" not in ctype:
                return None
            brut = r.read(taille_max)
        return brut.decode("utf-8", errors="replace")
    except Exception:
        return None


def variantes_domaine(p):
    """Domaines plausibles pour un prospect, enseigne commerciale d'abord."""
    bases = []
    for champ in ("nom_commercial", "nom"):
        valeur = p.get(champ) or ""
        # "BACAR, Aslam" = nom de personne : inutile comme nom de domaine
        if champ == "nom" and "," in valeur:
            continue
        for sep in ("", "-"):
            base = normaliser_nom(valeur, sep)
            # au-delà de ~25 caractères, plus personne ne dépose le domaine
            if 3 <= len(base) <= 25 and base not in bases:
                bases.append(base)
    urls = []
    for base in bases:
        for tld in (".fr", ".com"):
            urls.append(f"https://{base}{tld}")
    return urls[:REPASSE_MAX_DOMAINES]


def site_plausible(html, ligne):
    """Le domaine deviné appartient-il vraiment à ce prospect ?

    Un nom d'enseigne courant tombe souvent sur le site d'un homonyme ailleurs en
    France. On exige que la page cite la commune ou le code postal du prospect —
    sans quoi le site est rejeté plutôt que de risquer un faux contact."""
    texte = normaliser_nom(RE_BALISE.sub(" ", html or ""), "-")
    commune = normaliser_nom(ligne.get("commune") or "", "-")
    if commune and len(commune) >= 4 and commune in texte:
        return True
    for champ in ("adresse_siege", "adresse_bodacc"):
        m = re.search(r"\b(\d{5})\b", ligne.get(champ) or "")
        if m and m.group(1) in (html or ""):
            return True
    return False


def extraire_contacts(html):
    """Email et téléphone français trouvés dans une page. ('', '') si rien."""
    if not html:
        return "", ""
    texte = RE_BALISE.sub(" ", html)
    emails = []
    for e in RE_EMAIL.findall(html):  # sur le HTML brut : capte les mailto:
        bas = e.lower()
        if any(b in bas for b in EMAIL_BRUIT) or bas in emails:
            continue
        emails.append(bas)
    tels = []
    for t in RE_TEL.findall(texte):
        chiffres = re.sub(r"\D", "", t)
        if chiffres.startswith("33"):
            chiffres = "0" + chiffres[2:]
        if len(chiffres) == 10 and chiffres not in tels:
            tels.append(chiffres)
    tel = " ".join(re.findall(r"\d{2}", tels[0])) if tels else ""
    return (emails[0] if emails else ""), tel


def repasser_contacts(suivi, jours_min):
    """Re-cherche les coordonnées des prospects détectés il y a >= jours_min jours.

    Une société de moins de trois semaines n'a en général aucune présence en ligne ;
    passé ce délai, site et fiches apparaissent. On ne repasse que les prospects encore
    à contacter et sans coordonnées connues — une fois trouvées, elles restent dans
    suivi.csv."""
    aujourd_hui = date.today()
    candidats, recents = [], 0
    for ligne in suivi.values():
        if (ligne.get("statut") or STATUT_INITIAL) != STATUT_INITIAL:
            continue
        if ligne.get("telephone") or ligne.get("email"):
            continue
        try:
            age = (aujourd_hui - date.fromisoformat(ligne.get("date_detection", ""))).days
        except ValueError:
            continue
        if age < jours_min:
            continue
        # ne pas re-solliciter les mêmes sites tous les jours
        try:
            depuis = (aujourd_hui - date.fromisoformat(ligne["derniere_repasse"])).days
            if depuis < REPASSE_INTERVALLE:
                recents += 1
                continue
        except (KeyError, ValueError):
            pass
        candidats.append((age, ligne))
    candidats.sort(key=lambda c: -c[0])
    if recents:
        print(f"      ({recents} déjà repassé(s) il y a moins de {REPASSE_INTERVALLE} jours, ignoré(s))")

    trouves = []
    for i, (age, ligne) in enumerate(candidats, 1):
        print(f"      [{i}/{len(candidats)}] {ligne.get('nom', '')[:38]:<38} (J+{age})")
        for url in variantes_domaine(ligne):
            html = http_texte(url)
            if not html:
                continue
            page_contact = http_texte(url.rstrip("/") + "/contact")
            if not (site_plausible(html, ligne) or site_plausible(page_contact, ligne)):
                print(f"           ~ {url} existe mais ne cite pas {ligne.get('commune') or 'la commune'}"
                      " — écarté (homonyme probable)")
                continue
            email, tel = extraire_contacts(html)
            if not (email or tel):  # page d'accueil muette : tenter la page contact
                email, tel = extraire_contacts(page_contact)
            ligne["site"] = url
            if email or tel:
                ligne["email"], ligne["telephone"] = email, tel
                trouves.append(ligne)
                print(f"           -> {url}  {tel or ''} {email or ''}".rstrip())
            break  # site confirmé : on ne teste pas les autres variantes
        ligne["derniere_repasse"] = aujourd_hui.isoformat()
        time.sleep(0.3)  # courtoisie envers les sites visités
    return trouves


def scorer(p, naf_cibles):
    score, details = 0, []
    try:
        dc = p.get("date_creation") or p.get("date_immatriculation") or ""
        age = (date.today() - date.fromisoformat(dc)).days if dc else 999
    except ValueError:
        age = 999
    if age <= 30:
        score += 20; details.append("créé <30j (+20)")
    if p.get("naf") in naf_cibles:
        score += 25; details.append("NAF cible (+25)")
    elif not naf_cibles:
        score += 15; details.append("pas de filtre NAF (+15)")
    if not p.get("est_ei"):
        score += 10; details.append("société (+10)")
    if p.get("dirigeant") or p.get("dirigeants_rne"):
        score += 15; details.append("dirigeant identifié (+15)")
    if p.get("adresse_siege") or p.get("adresse_bodacc"):
        score += 10; details.append("adresse valide (+10)")
    if p.get("siret"):
        score += 10; details.append("SIRET confirmé (+10)")
    if p.get("activite_declaree"):
        score += 10; details.append("activité décrite (+10)")
    # Détecté avant l'ouverture : le meilleur moment pour approcher un commerce.
    if p.get("jours_avant_ouverture"):
        score += 15; details.append(f"ouvre dans {p['jours_avant_ouverture']}j (+15)")
    return score, "; ".join(details)


def export_contacts_trouves(out, tag, trouves, prefixe="contacts_trouves"):
    """Écrit les prospects devenus joignables.

    prefixe distingue les deux origines : la repasse web garde
    contacts_trouves_[DATE].csv, la recherche automatique (HERE/OSM) écrit
    contacts_auto_[DATE].csv."""
    path = out / f"{prefixe}_{tag}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["SIREN", "Entreprise", "Commune", "Téléphone", "Email",
                    "Site", "Détecté le", "Score"])
        for l in trouves:
            w.writerow([l.get("siren", ""), l.get("nom", ""), l.get("commune", ""),
                        l.get("telephone", ""), l.get("email", ""), l.get("site", ""),
                        l.get("date_detection", ""), l.get("score", "")])
    return path


def lancer_repasse(args, out, tag):
    """Repasse contacts : retourne le nombre de prospects devenus joignables."""
    suivi = charger_suivi()
    if suivi is None:
        print("  ! suivi.csv illisible — repasse annulée.")
        return 0
    if not suivi:
        print("      suivi.csv vide — rien à repasser.")
        return 0
    print(f"\n[Repasse] Prospects détectés il y a >= {args.repasse_jours} jours, "
          "encore à contacter et sans coordonnées :")
    trouves = repasser_contacts(suivi, args.repasse_jours)
    sauver_suivi(suivi)
    if trouves:
        chemin = export_contacts_trouves(out, tag, trouves)
        print(f"\n      {len(trouves)} prospect(s) devenu(s) joignable(s) -> {chemin}")
        for l in trouves:
            print(f"        {l.get('nom', '')[:38]:<38} {l.get('telephone', '') or '—':<16}"
                  f" {l.get('email', '') or ''}")
    else:
        print("      Aucune nouvelle coordonnée trouvée cette fois.")
    return len(trouves)


def lancer_rattrapage_contacts(args, out, tag):
    """Traite le stock de fiches sans contact d'un profil, sans collecte.

    Prévu pour les backlogs volumineux : les 3 910 restaurants de
    Nouvelle-Aquitaine collectés le 2026-07-27 n'ont ni coordonnées ni
    contact. Compter plus d'une heure — ce n'est pas interactif."""
    suivi = charger_suivi()
    if suivi is None:
        print("  ! suivi.csv illisible — rattrapage annulé.")
        return 0
    candidats = candidats_recherche_contact(suivi, date.today())
    if not candidats:
        print("      Aucune fiche en attente de contact.")
        return 0
    plafond = args.max_recherche_contact
    print(f"\n[Rattrapage contacts] {len(candidats)} fiche(s) éligible(s), "
          f"plafond {plafond}.")

    a_geocoder = [l for l in candidats[:plafond] if not position(l)]
    if a_geocoder:
        print(f"      Géocodage préalable de {len(a_geocoder)} adresse(s) "
              "via la Base Adresse Nationale...")
        geocodes = geocoder_suivi(a_geocoder)
        print(f"      {geocodes} position(s) résolue(s).")
        sauver_suivi(suivi)

    cle_here = charger_cle_here()
    if not cle_here:
        print("      (pas de clé HERE : colle ta clé gratuite (Freemium, sans CB) "
              f"dans {HERE_CLE_PATH.name} pour une bien meilleure couverture)")
    trouves = rechercher_contacts(candidats, cle_here, True, plafond,
                                  sauvegarde=lambda: sauver_suivi(suivi))
    sauver_suivi(suivi)
    if trouves:
        chemin = export_contacts_trouves(out, tag, trouves,
                                         prefixe="contacts_auto")
        print(f"\n      {len(trouves)} contact(s) trouvé(s) -> {chemin}")
    else:
        print("      Aucun contact trouvé cette fois.")
    return len(trouves)


def code_postal_de(ligne):
    """Code postal du prospect, extrait de son adresse de siège."""
    m = re.search(r"\b(\d{5})\b", ligne.get("adresse_siege") or "")
    return m.group(1) if m else ""


def tentatives_contact_de(ligne):
    """Compteur de tentatives d'une fiche, tolérant aux éditions Excel.

    suivi.csv est fait pour être ouvert dans Excel, qui réécrit volontiers
    '2' en '2.0' — et int('2.0') lève ValueError. La lecture doit donc être
    robuste des DEUX côtés : le filtre l'était, l'incrément ne l'était pas,
    si bien qu'une fiche retenue faisait planter l'exécution avant
    sauver_suivi() et avant tous les exports (la tâche planifiée du jour ne
    produisait rien, et les contacts trouvés pendant le run étaient perdus).
    D'où ce point de lecture unique."""
    brut = str(ligne.get("tentatives_contact") or "").strip()
    if not brut:
        return 0
    try:
        return max(0, int(float(brut.replace(",", "."))))
    except (TypeError, ValueError):
        return 0


def candidats_recherche_contact(suivi, aujourd_hui, sirens_prioritaires=None):
    """Fiches éligibles à une recherche de contact.

    Retenues : encore à contacter, sans coordonnées connues, tentatives non
    épuisées, et cooldown écoulé depuis la dernière tentative.

    sirens_prioritaires : les SIREN détectés par l'exécution en cours. Ils
    passent en tête, avant le backlog. Sans ce tri, ils sont en fin de liste
    (un dict conserve l'ordre d'insertion, et les nouveaux sont ajoutés à la
    fin) : avec 3 900 fiches en attente et un plafond de 100, un prospect du
    jour n'est jamais atteint — simulé sur les vraies données, aucun jour sur
    60. La spec exige au contraire « Prospects nouveaux : tentative
    immédiate »."""
    prioritaires = set(sirens_prioritaires or ())
    candidats = []
    for ligne in suivi.values():
        if (ligne.get("statut") or STATUT_INITIAL) != STATUT_INITIAL:
            continue
        if ligne.get("telephone") or ligne.get("email"):
            continue
        if tentatives_contact_de(ligne) >= RECHERCHE_CONTACT_MAX_TENTATIVES:
            continue
        derniere = ligne.get("derniere_recherche_contact") or ""
        if derniere:
            try:
                if (aujourd_hui - date.fromisoformat(derniere)).days < RECHERCHE_CONTACT_COOLDOWN:
                    continue
            except ValueError:
                pass
        candidats.append(ligne)
    if prioritaires:
        # Tri stable : les prospects du jour d'abord, le backlog inchangé après.
        candidats.sort(key=lambda l: l.get("siren", "") not in prioritaires)
    return candidats


def rechercher_contacts(candidats, cle_here, mode_rattrapage, plafond,
                        sauvegarde=None):
    """Renseigne telephone / site / source_contact sur les fiches candidates.

    Les dictionnaires de `candidats` sont ceux de suivi.csv : les modifier
    met à jour le suivi directement, d'où l'absence de paramètre `suivi`.

    Deux sources, toutes deux gratuites : HERE d'abord (meilleure couverture,
    250 000 requêtes/mois sans carte bancaire), OSM en repli. Google Places a
    été retiré le 2026-08-05 : le champ téléphone bascule systématiquement la
    requête dans le SKU "Places API Text Search Enterprise", facturé sans
    réel volume gratuit protecteur — 93,67 € constatés sur ~2000 fiches
    traitées. Voir README, section « Recherche de contact avant visite ».

    plafond = nombre de FICHES traitées (chaque fiche déclenche 1 ou 2 appels
    selon que la première source aboutit).

    sauvegarde = callable optionnel invoqué toutes les SAUVEGARDE_TOUS_LES
    fiches. Indispensable en rattrapage : le traitement dure des heures et la
    relance doit reprendre là où elle s'est arrêtée — les fiches déjà tentées
    sortent ensuite d'elles-mêmes par le cooldown.

    Une source qui ne répond pas (None) n'est pas une source qui ne trouve
    rien ({}) : la fiche n'a alors pas été réellement évaluée et ne consomme
    pas une de ses 6 tentatives. Sans cette distinction, un rate-limit
    d'Overpass sur un rattrapage de 4 000 fiches épuisait tout le backlog en
    six exécutions, sans qu'aucune fiche n'ait été sondée pour de bon.

    HERE est toujours tenté en premier, y compris en rattrapage : son quota
    (250 000 requêtes/mois) reste très large face à un backlog de quelques
    milliers de fiches, alors qu'attendre sur un Overpass saturé avant de s'y
    replier coûtait des heures pour rien (constaté le 2026-08-06).

    OSM a son propre disjoncteur : après OSM_DISJONCTEUR_SEUIL échecs complets
    consécutifs (les 4 miroirs Overpass à plat), la source est mise en pause
    OSM_DISJONCTEUR_PAUSE secondes — inutile de retaper 4 miroirs saturés à
    chaque fiche quand ils le sont déjà pour les précédentes.

    Retourne les fiches devenues joignables."""
    aujourd_hui = date.today().isoformat()
    ordre = ("here", "osm")
    trouves, traitees, non_evaluees = [], 0, 0
    osm_echecs_consecutifs, osm_pause_jusqu_a = 0, 0.0
    for ligne in candidats:
        if traitees >= plafond:
            print(f"      Plafond de {plafond} fiche(s) atteint — le reste attendra "
                  "la prochaine exécution.")
            break
        pos = position(ligne)
        biais = pos or ligne.get("_biais_approx")
        nom, commune = ligne.get("nom", ""), ligne.get("commune", "")
        cp = code_postal_de(ligne)
        resultat, source, panne, evaluee = {}, "", False, False
        for src in ordre:
            if src == "here":
                if not cle_here:
                    continue
                reponse = chercher_here(nom, commune, cp, biais, cle_here)
            else:
                if not pos:
                    continue  # pos strict : jamais le centroïde approximatif ici
                maintenant = time.monotonic()
                if maintenant < osm_pause_jusqu_a:
                    panne = True  # disjoncteur ouvert : Overpass a trop échoué récemment
                    continue
                reponse = chercher_osm(nom, pos)
                if reponse is None:
                    osm_echecs_consecutifs += 1
                    if osm_echecs_consecutifs >= OSM_DISJONCTEUR_SEUIL:
                        osm_pause_jusqu_a = maintenant + OSM_DISJONCTEUR_PAUSE
                        print(f"      ! Overpass injoignable {OSM_DISJONCTEUR_SEUIL} fois de "
                              f"suite — pause de {OSM_DISJONCTEUR_PAUSE}s avant nouvel essai.")
                else:
                    osm_echecs_consecutifs = 0
            if reponse is None:      # source injoignable, pas source muette
                panne = True
                continue
            evaluee = True  # une source a répondu, même sans rien trouver
            if reponse:
                resultat, source = reponse, src
                break
        # Une seule pause par fiche, quel que soit le nombre de sources
        # interrogées : à l'intérieur de la boucle, le break du cas succès la
        # sautait entièrement (rafale vers Overpass), et un double échec en
        # aurait déclenché deux (inutile — une fois suffit à respecter le
        # ~1 requête/seconde visé).
        time.sleep(RECHERCHE_CONTACT_PAUSE)
        traitees += 1
        if not evaluee and panne:
            # Incident réseau sur TOUTES les sources tentées : la fiche reste
            # intacte, elle repassera au prochain run sans avoir consommé de
            # tentative. Une source qui a répondu (même sans rien trouver)
            # suffit à évaluer la fiche quel que soit le sort des autres —
            # sinon un simple 429 Overpass efface une réponse HERE propre.
            non_evaluees += 1
        else:
            ligne["derniere_recherche_contact"] = aujourd_hui
            ligne["tentatives_contact"] = str(tentatives_contact_de(ligne) + 1)
        if resultat:
            if resultat.get("telephone"):
                ligne["telephone"] = resultat["telephone"]
            if resultat.get("site") and not ligne.get("site"):
                ligne["site"] = resultat["site"]
            ligne["source_contact"] = source
            trouves.append(ligne)
            print(f"      -> {nom[:38]:<38} {ligne.get('telephone') or '—':<16} ({source})")
        if sauvegarde and traitees % SAUVEGARDE_TOUS_LES == 0:
            sauvegarde()
    if non_evaluees:
        print(f"      ! {non_evaluees} fiche(s) non évaluée(s) : source "
              "injoignable (quota, blocage ou réseau). Leurs tentatives n'ont "
              "pas été consommées — relance plus tard.")
    return trouves


def construire_parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dept", default="33",
                    help="département(s) : '33', '33,24,40', ou 'FR' pour la France entière")
    ap.add_argument("--max-bodacc", type=int, default=BODACC_PLAFOND,
                    help=f"avis BODACC max par famille (défaut {BODACC_PLAFOND})")
    ap.add_argument("--max-enrichissement", type=int, default=ENRICHISSEMENT_PLAFOND,
                    help=f"appels max à l'API Recherche d'Entreprises (défaut {ENRICHISSEMENT_PLAFOND})")
    ap.add_argument("--sans-bodacc", action="store_true",
                    help="Sirene seul : plus rapide en national, Sirene couvre déjà toutes les immatriculations")
    ap.add_argument("--profil", default="",
                    help="cloisonne l'état et les exports : --profil national écrit dans "
                         "suivi_national.csv et exports/national/. Permet de faire tourner "
                         "une veille nationale et une prospection locale sans qu'elles se mélangent")
    ap.add_argument("--purge-suivi", type=int, default=0,
                    help="retirer du suivi les prospects jamais traités de plus de N jours "
                         "(0 = pas de purge ; recommandé 180 en national)")
    ap.add_argument("--complet", action="store_true",
                    help="ignorer l'incrémental et rebalayer toute la fenêtre --jours "
                         "(par défaut, dès qu'un état existe, la collecte est incrémentale "
                         "sur dateDernierTraitementUniteLegale)")
    ap.add_argument("--depuis", default="",
                    help="forcer le point de départ incrémental (AAAA-MM-JJ ou AAAA-MM-JJTHH:MM:SS)")
    ap.add_argument("--horizon", type=int, default=0,
                    help="inclure les créations à venir jusqu'à N jours (les dossiers sont "
                         "traités avant la prise d'effet : ~11 800 créations futures sont "
                         "déjà enregistrées)")
    ap.add_argument("--entreprises-seules", action="store_true",
                    help="ne garder que les SIREN inédits (exclut les nouveaux établissements "
                         "de groupes existants, ~50%% du flux)")
    ap.add_argument("--naf", default="", help="codes NAF cibles séparés par des virgules (ex: 56.10A,56.10C). Vide = tous")
    ap.add_argument("--jours", type=int, default=3, help="fenêtre de parution BODACC en jours (défaut 3)")
    ap.add_argument("--score-min", type=int, default=50)
    ap.add_argument("--cessions", action="store_true",
                    help="inclure aussi les ventes/cessions de fonds de commerce (repreneurs)")
    ap.add_argument("--tout", action="store_true",
                    help="checklist complète : ignorer le suivi (statuts) et re-lister les déjà vus")
    ap.add_argument("--rayon", type=float, default=0,
                    help="ne garder que les prospects à moins de N km du centre (0 = tout le département)")
    ap.add_argument("--centre", default="",
                    help="centre des tournées : 'lat,lon' ou un lieu ('Bordeaux', 'Libourne'). Défaut : Bordeaux")
    ap.add_argument("--tournee-km", type=float, default=TOURNEE_SEUIL_KM,
                    help=f"deux prospects à moins de N km sont dans la même tournée (défaut {TOURNEE_SEUIL_KM:g})")
    ap.add_argument("--repasse", action="store_true",
                    help="re-chercher les coordonnées des prospects anciens devenus joignables")
    ap.add_argument("--repasse-jours", type=int, default=REPASSE_JOURS_DEFAUT,
                    help=f"âge minimum d'un prospect pour être repassé (défaut {REPASSE_JOURS_DEFAUT})")
    ap.add_argument("--repasse-seule", action="store_true",
                    help="ne faire que la repasse contacts, sans collecte BODACC/Sirene")
    ap.add_argument("--sans-recherche-contact", action="store_true",
                    help="désactive la recherche de contact (HERE / OpenStreetMap)")
    ap.add_argument("--max-recherche-contact", type=int, default=RECHERCHE_CONTACT_PLAFOND,
                    help=f"nombre de fiches traitées par exécution (défaut {RECHERCHE_CONTACT_PLAFOND})")
    ap.add_argument("--rattrapage-contacts", action="store_true",
                    help="traite le stock de fiches sans contact du profil, sans collecte")
    return ap


def main():
    args = construire_parser().parse_args()
    naf_cibles = {c.strip() for c in args.naf.split(",") if c.strip()}

    # Cloisonnement par profil : chaque veille garde son propre état et ses exports
    global RATTRAPAGE_PATH, SUIVI_PATH, ETAT_PATH
    racine = Path(__file__).parent
    profil = re.sub(r"[^A-Za-z0-9_-]", "", args.profil)
    if profil:
        RATTRAPAGE_PATH = racine / f"rattrapage_{profil}.json"
        SUIVI_PATH = racine / f"suivi_{profil}.csv"
        ETAT_PATH = racine / f"etat_{profil}.json"
    dossier_exports = racine / "exports" / profil if profil else racine / "exports"

    if args.repasse_seule:
        out = dossier_exports
        out.mkdir(parents=True, exist_ok=True)
        lancer_repasse(args, out, date.today().isoformat())
        return

    if args.rattrapage_contacts:
        out = dossier_exports
        out.mkdir(parents=True, exist_ok=True)
        lancer_rattrapage_contacts(args, out, date.today().isoformat())
        return

    date_min = (date.today() - timedelta(days=args.jours)).isoformat()
    depts = normaliser_depts(args.dept)
    zone = "France entière" if not depts else "dépt " + ",".join(depts)

    # Collecte incrémentale : on repart du dernier traitement vu, pas d'une fenêtre fixe.
    etat = charger_etat()
    debut_execution = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    depuis_traitement = args.depuis or ("" if args.complet else etat.get("derniere_collecte", ""))
    if depuis_traitement:
        print(f"[0/4] Mode incrémental : mouvements Sirene depuis {depuis_traitement} "
              f"(exécution n°{etat.get('executions', 0) + 1}).")
    elif not args.complet and cle_sirene_presente():
        print("[0/4] Première collecte : balayage complet, l'incrémental prendra le relais ensuite.")
    annonces = []
    if args.sans_bodacc:
        print(f"[1/4] Collecte : Sirene seul ({zone}), BODACC désactivé.")
    else:
        familles = ["creation"] + (["vente"] if args.cessions else [])
        print(f"[1/4] Collecte BODACC : {' + '.join(familles)} — {zone}, parutions >= {date_min}...")
        for famille in familles:
            annonces.extend(collecte_bodacc(depts, date_min, famille, args.max_bodacc))
        print(f"      {len(annonces)} avis trouvés.")

    # Déduplication par SIREN
    vus, prospects = set(), []
    for a in annonces:
        p = parse_annonce(a)
        if p["siren"] and p["siren"] not in vus:
            vus.add(p["siren"])
            prospects.append(p)

    # API Sirene INSEE : capte aussi les micro-entrepreneurs hors RCS
    cle_sirene = charger_cle_sirene()
    ajoutes_sirene = 0
    if cle_sirene:
        cible = f", NAF {','.join(sorted(naf_cibles))}" if naf_cibles else ""
        futur = f", + {args.horizon}j d'ouvertures à venir" if args.horizon else ""
        print(f"      + API Sirene INSEE : créations depuis {date_min} ({zone}{cible}{futur})...")
        for p in collecte_sirene(depts, date_min, cle_sirene, naf_cibles,
                                 args.entreprises_seules, depuis_traitement, args.horizon):
            if p["siren"] and p["siren"] not in vus:
                vus.add(p["siren"])
                prospects.append(p)
                ajoutes_sirene += 1
        print(f"      {ajoutes_sirene} établissement(s) Sirene ajoutés (micro-entrepreneurs inclus).")
    else:
        print("      (pas de clé Sirene : micro-entrepreneurs non couverts — colle ta clé"
              f" dans {SIRENE_CLE_PATH.name} ou la variable SIRENE_API_KEY)")

    # File de rattrapage : SIREN des jours précédents restés sans fiche INSEE
    # (l'API Recherche d'Entreprises a 2-3 jours de retard sur BODACC).
    rattrapage = charger_rattrapage()
    for siren, en_attente in rattrapage.items():
        if siren not in vus:
            vus.add(siren)
            copie = dict(en_attente)
            copie["_rattrapage"] = True
            prospects.append(copie)
    print(f"[2/4] Enrichissement de {len(prospects)} SIREN "
          f"(dont {len(rattrapage)} en rattrapage) via l'API Recherche d'Entreprises...")

    # Pré-filtrage sectoriel AVANT enrichissement : un prospect dont le NAF est déjà
    # connu (source Sirene) et hors cible ne mérite pas un appel d'API. À l'échelle
    # nationale c'est ce qui rend le pipeline tenable.
    exclus_rgpd, recuperes = 0, 0
    if naf_cibles:
        avant = len(prospects)
        prospects = [p for p in prospects
                     if not p.get("naf") or p["naf"] in naf_cibles]
        ecartes_naf = avant - len(prospects)
        if ecartes_naf:
            print(f"      {ecartes_naf} écarté(s) hors secteur avant enrichissement.")

    a_enrichir = [p for p in prospects if not (p.get("_sirene") and p.get("est_ei"))]
    if len(a_enrichir) > args.max_enrichissement:
        print(f"      ! {len(a_enrichir)} fiches à enrichir > plafond {args.max_enrichissement}. "
              "Les fiches Sirene restent exploitables (SIRET, NAF, adresse) mais sans "
              "dirigeants RNE. Réduis --jours, cible des NAF, ou relève --max-enrichissement.")
        # priorité aux prospects sans NAF : eux ont besoin de l'enrichissement pour être filtrés
        a_enrichir.sort(key=lambda p: bool(p.get("naf")))
        a_enrichir = a_enrichir[:args.max_enrichissement]
    a_enrichir_ids = {id(p) for p in a_enrichir}

    for i, p in enumerate(prospects, 1):
        if i % 100 == 0:
            print(f"      ... {i}/{len(prospects)}")
        if id(p) not in a_enrichir_ids:
            continue  # fiche Sirene déjà complète, dirigeant = l'entrepreneur lui-même
        fiche = enrichir(p["siren"])
        if fiche:
            if p.get("_sirene"):
                # ne compléter que les champs vides (dirigeants RNE surtout) : le SIRET
                # Sirene est celui du nouvel établissement, pas forcément le siège
                p.update({k: v for k, v in fiche.items() if not p.get(k)})
            else:
                p.update(fiche)
            if rattrapage.pop(p["siren"], None) is not None:
                recuperes += 1
        elif not p.get("_sirene"):
            attente = rattrapage.get(p["siren"]) or \
                {k: v for k, v in p.items() if not k.startswith("_")}
            attente["tentatives"] = attente.get("tentatives", 0) + 1
            if attente["tentatives"] <= RATTRAPAGE_MAX_TENTATIVES:
                rattrapage[p["siren"]] = attente
            else:
                rattrapage.pop(p["siren"], None)
        time.sleep(0.15)  # ~7 req/s max, l'API est limitée
    sauver_rattrapage(rattrapage)
    print(f"      Rattrapage : {recuperes} fiche(s) complétée(s), {len(rattrapage)} en attente.")

    # Filtrage : actifs, diffusibles ; NAF si filtre demandé
    filtres = []
    for p in prospects:
        if p.get("statut_diffusion") == "P":
            exclus_rgpd += 1
            continue
        if p.get("etat") in ("C", "F"):  # unité cessée / établissement fermé
            continue
        if naf_cibles and p.get("naf") and p["naf"] not in naf_cibles:
            continue
        filtres.append(p)
    print(f"[3/4] Filtrage : {len(filtres)} retenus ({exclus_rgpd} exclus non-diffusibles RGPD).")

    # Géolocalisation : coordonnées de l'API si présentes, sinon géocodage de l'adresse
    # (BAN, gratuite). Fait après le filtrage NAF pour limiter le nombre de requêtes.
    # Mode terrain (rayon ou centre explicite) : coordonnées et tournées de porte-à-porte.
    # Mode national : le géocodage et les distances depuis un centre unique n'ont pas de
    # sens — regroupement par département, et on économise des centaines de requêtes.
    mode_terrain = args.rayon > 0 or bool(args.centre)
    centre, centre_libelle = resoudre_centre(args.centre) if mode_terrain else (CENTRE_DEFAUT, "")
    a_geocoder = [p for p in filtres if not position(p)] if mode_terrain else []
    if a_geocoder:
        print(f"      Géocodage de {len(a_geocoder)} adresse(s) via la Base Adresse Nationale...")
        for p in a_geocoder:
            point = geocoder(p.get("adresse_siege") or p.get("adresse_bodacc"))
            if point:
                p["latitude"], p["longitude"] = point
            time.sleep(0.1)

    hors_rayon, sans_position = 0, 0
    for p in filtres:
        point = position(p) if mode_terrain else None
        p["distance_km"] = round(distance_km(*centre, *point), 1) if point else ""
        if mode_terrain and not point:
            sans_position += 1
    if args.rayon > 0:
        avant = len(filtres)
        # sans coordonnées = on garde (prudence) : un prospect n'est pas écarté sur une
        # adresse que la BAN n'a pas su résoudre.
        filtres = [p for p in filtres
                   if not position(p) or p["distance_km"] <= args.rayon]
        hors_rayon = avant - len(filtres)
        print(f"      Rayon {args.rayon:g} km autour de {centre_libelle} : "
              f"{len(filtres)} retenus, {hors_rayon} écartés"
              + (f", {sans_position} sans coordonnées (conservés)" if sans_position else "") + ".")

    for p in filtres:
        commune = commune_de(p)
        if commune != "?":
            p["commune"] = commune
        p["score"], p["score_detail"] = scorer(p, naf_cibles)
        p["naf_libelle"] = NAF_LIB.get(p.get("naf", ""), "")
        nom_q = urllib.parse.quote_plus(f'{p["nom"]} {p.get("commune") or ""} contact')
        p["recherche_contact"] = f"https://www.google.com/search?q={nom_q}"
        p["qualite_contact"] = "Moyenne" if (p.get("dirigeant") or p.get("dirigeants_rne")) else "Basse"
        p["recommandation"] = ("Appel prioritaire" if p["score"] >= 70
                               else "Mail first" if p["score"] >= args.score_min
                               else "Relance manuelle")
    filtres.sort(key=lambda p: p["score"], reverse=True)
    if mode_terrain:
        grouper_tournees(filtres, centre, args.tournee_km)
    else:
        grouper_par_departement(filtres)

    # Mini-CRM : suivi.csv — statuts édités dans Excel préservés, nouveaux ajoutés.
    suivi = charger_suivi()
    suivi_ok = suivi is not None
    if not suivi_ok:
        suivi = {}
    aujourd_hui = date.today().isoformat()
    nouveaux = 0
    for p in filtres:
        existant = suivi.get(p["siren"])
        if existant:
            p["_nouveau"] = False
            p["statut_suivi"] = (existant.get("statut") or STATUT_INITIAL).strip()
            existant["score"] = str(p["score"])
            completer_fiche_suivi(existant, p)
            if p.get("naf") and not existant.get("naf"):  # fiche complétée par rattrapage
                existant["naf"] = p["naf"]
                existant["commune"] = p.get("commune", existant.get("commune", ""))
        else:
            p["_nouveau"] = True
            p["statut_suivi"] = STATUT_INITIAL
            nouveaux += 1
            suivi[p["siren"]] = {
                "siren": p["siren"], "nom": p.get("nom", ""),
                "commune": p.get("commune", ""), "naf": p.get("naf", ""),
                "score": str(p["score"]), "type_avis": p.get("type_avis", ""),
                "date_detection": aujourd_hui, "statut": STATUT_INITIAL, "notes": "",
                "adresse_siege": p.get("adresse_siege") or p.get("adresse_bodacc", ""),
                "latitude": p.get("latitude", ""), "longitude": p.get("longitude", ""),
            }

    # Recherche de contact : avant la sauvegarde et les exports, pour que le
    # téléphone trouvé figure dans la checklist et les tournées du jour même.
    contacts_trouves = []
    if not args.sans_recherche_contact and suivi_ok:
        # Les prospects détectés aujourd'hui passent devant le backlog : sinon,
        # dès que celui-ci dépasse le plafond, ils ne sont jamais sondés.
        candidats = candidats_recherche_contact(
            suivi, date.today(), {p["siren"] for p in filtres})
        if candidats:
            a_traiter = candidats[:args.max_recherche_contact]
            print(f"\n[Contacts] Recherche sur {len(a_traiter)} fiche(s) "
                  f"({len(candidats)} éligible(s))...")
            sans_position = [l for l in a_traiter if not position(l)]
            if sans_position:
                geocoder_suivi(sans_position)
            contacts_trouves = rechercher_contacts(
                a_traiter, charger_cle_here(), False,
                args.max_recherche_contact)

    # Le contact vient d'être écrit dans suivi.csv : le reporter sur les
    # prospects du jour pour qu'il apparaisse dans les exports.
    for p in filtres:
        ligne = suivi.get(p["siren"]) or {}
        p["telephone"] = ligne.get("telephone", "")
        p["email"] = ligne.get("email", "")

    if suivi_ok:
        purges = purger_suivi(suivi, args.purge_suivi)
        if purges:
            print(f"      Suivi purgé : {purges} prospect(s) jamais traité(s) retiré(s).")
        sauver_suivi(suivi)

    # Export
    out = dossier_exports
    out.mkdir(parents=True, exist_ok=True)
    tag = date.today().isoformat()

    # Avant tout retour anticipé : les contacts trouvés pendant cette exécution
    # sont un livrable à part entière, indépendant de la collecte. Écrit plus
    # bas, cet export était sauté par le `return` de « exports du jour
    # conservés intacts » — cas très courant, une 2e exécution le même jour ne
    # ramène rien de neuf mais traite 100 nouvelles fiches de contact. Le
    # livrable disparaissait alors sans un mot.
    if contacts_trouves:
        chemin = export_contacts_trouves(out, tag, contacts_trouves,
                                         prefixe="contacts_auto")
        print(f"      {len(contacts_trouves)} contact(s) trouvé(s) -> {chemin}")

    cols = ["siret", "siren", "nom", "nom_commercial", "type_avis", "type_creation",
            "jours_avant_ouverture", "date_creation_siren", "date_traitement",
            "naf", "naf_libelle",
            "activite_declaree", "adresse_siege", "adresse_bodacc", "commune",
            "tournee", "distance_km", "dirigeant", "dirigeants_rne",
            "telephone", "email",
            "date_creation", "date_immatriculation",
            "date_parution", "score", "qualite_contact", "recommandation", "statut_suivi",
            "score_detail", "recherche_contact", "annuaire_url", "url_bodacc"]

    def export(nom_fichier, lignes):
        path = out / nom_fichier
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols, delimiter=";", extrasaction="ignore")
            w.writeheader()
            for p in lignes:
                w.writerow({c: p.get(c, "") for c in cols})
        return path

    # L'horodatage n'avance que si la collecte Sirene a réellement abouti : en cas
    # d'échec réseau, la prochaine exécution repart du même point et ne perd rien.
    if cle_sirene and (ajoutes_sirene or depuis_traitement):
        etat["derniere_collecte"] = debut_execution
        etat["executions"] = etat.get("executions", 0) + 1
        etat["dernier_volume"] = ajoutes_sirene
        sauver_etat(etat)

    # Une collecte incrémentale sans nouveauté ne doit pas écraser les exports du jour
    # par des fichiers vides (cas d'une relance manuelle quelques minutes plus tard).
    if not filtres and (out / f"extraction_brute_{tag}.csv").exists():
        print(f"[4/4] Aucun mouvement depuis {depuis_traitement or 'la dernière collecte'} — "
              "exports du jour conservés intacts.")
        if args.repasse:
            lancer_repasse(args, out, tag)
        return

    f1 = export(f"extraction_brute_{tag}.csv", filtres)

    # Checklist : nouveaux prospects du jour + fiches complétées par le rattrapage,
    # en excluant tout ce qui a déjà été traité (statut != a_contacter dans suivi.csv).
    def a_prospecter(p):
        if p["score"] < args.score_min:
            return False
        if args.tout or not suivi_ok:
            return True
        if p["statut_suivi"] != STATUT_INITIAL:
            return False
        return p["_nouveau"] or (p.get("_rattrapage") and p.get("siret"))

    checklist = [p for p in filtres if a_prospecter(p)]
    f2 = export(f"checklist_prioritaire_{tag}.csv", checklist)

    # Feuille de route : la checklist regroupée par tournée, avec l'itinéraire Maps.
    groupes = {}
    for p in checklist:
        groupes.setdefault(p.get("tournee", "Non géolocalisé"), []).append(p)
    f4 = out / f"tournees_{tag}.csv"
    with open(f4, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Tournée", "Étape", "Score", "Entreprise", "Activité",
                    "Adresse", "Distance centre (km)", "Dirigeant",
                    "Téléphone", "Itinéraire Maps"])
        # tournées les plus prometteuses d'abord (meilleur score, puis nombre d'arrêts)
        for nom, groupe in sorted(groupes.items(),
                                  key=lambda kv: (max(p["score"] for p in kv[1]), len(kv[1])),
                                  reverse=True):
            groupe.sort(key=lambda p: (p.get("distance_km") if p.get("distance_km") != "" else 999))
            lien = (lien_itineraire(centre, groupe)
                    if mode_terrain and nom != "Non géolocalisé" else "")
            for i, p in enumerate(groupe, 1):
                w.writerow([nom if i == 1 else "", i, p["score"], p.get("nom", ""),
                            p.get("naf_libelle") or p.get("naf", ""),
                            p.get("adresse_siege") or p.get("adresse_bodacc", ""),
                            p.get("distance_km", ""),
                            p.get("dirigeant") or p.get("dirigeants_rne", ""),
                            p.get("telephone", ""),
                            lien if i == 1 else ""])
            w.writerow([])

    stats_naf = Counter(f'{p.get("naf", "?")} {p.get("naf_libelle", "")}'.strip() for p in filtres)
    f3 = out / f"statistiques_{tag}.csv"
    with open(f3, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Indicateur", "Valeur"])
        w.writerow(["Avis BODACC collectés", len(annonces)])
        w.writerow(["SIREN uniques", len(prospects)])
        w.writerow(["Exclus non-diffusibles (RGPD)", exclus_rgpd])
        w.writerow(["Prospects retenus", len(filtres)])
        w.writerow([f"Checklist (score >= {args.score_min})", len(checklist)])
        w.writerow(["Établissements Sirene ajoutés (micro incl.)", ajoutes_sirene])
        if args.rayon > 0:
            w.writerow([f"Écartés hors rayon {args.rayon:g} km ({centre_libelle})", hors_rayon])
        w.writerow(["Départements couverts" if not mode_terrain else "Tournées constituées",
                    len([g for g in groupes if g != "Non géolocalisé"])])
        w.writerow(["Nouveaux prospects (suivi)", nouveaux])
        w.writerow(["Fiches complétées par rattrapage", recuperes])
        w.writerow(["SIREN en attente de rattrapage", len(rattrapage)])
        w.writerow(["Score moyen", round(sum(p["score"] for p in filtres) / len(filtres), 1) if filtres else 0])
        w.writerow([])

        # Lecture analytique du flux : ce que la donnée brute dit du tissu économique
        creations = sum(1 for p in filtres if p.get("type_creation") == "entreprise")
        etabs = sum(1 for p in filtres if p.get("type_creation") == "établissement")
        micro = sum(1 for p in filtres if p.get("est_ei"))
        futures = sum(1 for p in filtres if p.get("jours_avant_ouverture"))
        if depuis_traitement:
            w.writerow(["Collecte incrémentale depuis", depuis_traitement])
        w.writerow(["Ouvertures à venir détectées", futures])
        w.writerow(["Nouvelles entreprises (SIREN inédit)", creations])
        w.writerow(["Nouveaux établissements (SIREN existant)", etabs])
        w.writerow(["Entrepreneurs individuels / micro", micro])
        w.writerow(["Sociétés", len(filtres) - micro])
        w.writerow([])
        w.writerow(["Répartition par NAF", ""])
        for naf, n in stats_naf.most_common(25):
            w.writerow([naf, n])
        w.writerow([])
        w.writerow(["Répartition par département", ""])
        for dept, n in Counter(departement_de(p) or "??" for p in filtres).most_common(30):
            w.writerow([dept, n])
        w.writerow([])
        w.writerow(["Répartition par commune (top 25)", ""])
        for com, n in Counter(commune_de(p) for p in filtres).most_common(25):
            w.writerow([com, n])

    print(f"[4/4] Export terminé :")
    print(f"      {f1}\n      {f2}\n      {f3}\n      {f4}")
    print(f"\nChecklist prioritaire : {len(checklist)} prospects (score >= {args.score_min}).")
    for p in checklist[:10]:
        print(f"  {p['score']:>3}/100  {p['nom'][:40]:<40} {p.get('naf', ''):<7} {p.get('commune', '')}  -> {p['recommandation']}")
    if not checklist and filtres and not args.tout:
        print("  (aucun nouveau — les prospects du jour sont déjà dans suivi.csv ; "
              "utilise --tout pour les re-lister)")

    if groupes and mode_terrain:
        print(f"\nTournées (centre : {centre_libelle}) :")
        for nom, groupe in sorted(groupes.items(),
                                  key=lambda kv: (max(p["score"] for p in kv[1]), len(kv[1])),
                                  reverse=True):
            dists = [p["distance_km"] for p in groupe if p.get("distance_km") != ""]
            portee = f"{min(dists):g}-{max(dists):g} km du centre" if dists else "sans coordonnées"
            print(f"  {len(groupe):>2} arrêt(s)  {nom:<34} {portee}")
    elif groupes:
        top = sorted(groupes.items(), key=lambda kv: -len(kv[1]))[:12]
        print(f"\nRépartition géographique ({len(groupes)} départements) — top 12 :")
        for nom, groupe in top:
            print(f"  {len(groupe):>4}  {nom}")

    if args.repasse:
        # suivi.csv vient d'être réécrit : la repasse repart de l'état à jour
        lancer_repasse(args, out, tag)


if __name__ == "__main__":
    sys.exit(main())
