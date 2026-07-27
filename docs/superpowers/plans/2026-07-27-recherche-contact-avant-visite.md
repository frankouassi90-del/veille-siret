# Recherche de contact avant visite — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remplir automatiquement le téléphone d'un prospect **avant** la visite terrain, en interrogeant Google Places puis OpenStreetMap, avec un mode rattrapage pour les backlogs de plusieurs milliers de fiches.

**Architecture:** Un nouveau module `contacts_sources.py` isole les deux sources de données sous forme de fonctions pures et testables (requête HTTP + parsing + garde-fous). `veille_prospection.py` garde l'orchestration : sélection des candidats, cooldown, persistance, exports. L'import est unidirectionnel (`veille_prospection` → `contacts_sources`), jamais l'inverse.

**Tech Stack:** Python 3.11.15, **stdlib uniquement**, tests en `unittest` + `unittest.mock`.

## Global Constraints

- **Aucune dépendance externe.** Le venv (`C:\Users\frank\AppData\Local\hermes\hermes-agent\venv`) n'a **ni pip ni pytest**. Tout `import` doit venir de la stdlib. Vérifié le 2026-07-27.
- **Tests en `unittest`**, jamais pytest. Exécution : `python -m unittest <module> -v` depuis `C:\Users\frank\Desktop\veille-siret`.
- **Aucun test ne touche le réseau.** Les fonctions de transport HTTP sont patchées via `unittest.mock.patch`.
- **CSV** : séparateur `;`, encodage `utf-8-sig`, pour ouverture directe dans Excel.
- **Interpréteur** : `C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe` — le `python` du PATH n'est pas celui du projet.
- **Sources interdites** (rappel de la spec) : pas de scraping LinkedIn/Facebook, pas de numéro personnel de dirigeant, pas de coordonnée de tiers non prospect. Uniquement ce que l'entreprise a publié comme contact professionnel.
- **Format téléphone** : `05 56 12 34 56` (paires séparées par une espace), identique à ce que produit déjà `extraire_contacts()`.
- **Clés API** : jamais commitées. `google_places_cle.txt` est déjà dans `.gitignore`.

## Décisions d'implémentation prises sur la spec

Deux points où la spec laissait une ambiguïté, tranchés ici :

1. **`--max-recherche-contact` compte des FICHES, pas des appels API.** La spec dit « appels API » mais son propre exemple (`--max-recherche-contact 4000` pour 3 910 fiches) n'a de sens qu'en fiches — chaque fiche pouvant déclencher 1 ou 2 appels selon que la première source aboutit. Le libellé d'aide dira « fiches ».
2. **Le repli « centroïde de commune » n'est jamais persisté.** `latitude`/`longitude` dans `suivi.csv` signifient toujours « position du local ». Un centroïde de commune est calculé en mémoire pour le seul `locationBias` de Places et disparaît en fin d'exécution — sinon une exécution ultérieure le prendrait pour une position exacte et l'utiliserait pour le rayon OSM de 500 m, ce que la spec interdit explicitement.

## File Structure

| Fichier | Responsabilité |
|---|---|
| `contacts_sources.py` *(créé)* | Sources de contact : normalisation, garde-fous, transport HTTP, `chercher_places()`, `chercher_osm()`. Aucune connaissance de `suivi.csv` ni des arguments CLI. |
| `test_contacts_sources.py` *(créé)* | Tests unitaires du module ci-dessus, réseau mocké. |
| `veille_prospection.py` *(modifié)* | Orchestration : colonnes de suivi, sélection des candidats, géocodage différé, modes, CLI, exports. |
| `test_veille_contacts.py` *(créé)* | Tests des fonctions d'orchestration ajoutées au script principal. |
| `veille_national.cmd` *(modifié)* | Ajout de `--sans-recherche-contact`. |
| `README.md` *(modifié)* | Documentation des nouveaux flags et du mode rattrapage. |

---

### Task 1: Module `contacts_sources.py` — normalisation et garde-fous

Fondation testable des deux sources. `normaliser_nom` et `FORMES_JURIDIQUES` **déménagent** depuis `veille_prospection.py` pour éviter une duplication et un import circulaire.

**Files:**
- Create: `contacts_sources.py`
- Create: `test_contacts_sources.py`
- Modify: `veille_prospection.py` (retirer `FORMES_JURIDIQUES` et `normaliser_nom` ; n'importer que `normaliser_nom`)

**Interfaces:**
- Consumes: rien (premier task)
- Produces:
  - `FORMES_JURIDIQUES: set[str]`
  - `normaliser_nom(nom: str, sep: str = "") -> str`
  - `normaliser_tel(brut: str) -> str` — `"+33 5 56 12 34 56"` → `"05 56 12 34 56"`, `""` si non exploitable
  - `contact_plausible(adresse_resultat: str, commune: str, code_postal: str) -> bool`
  - `noms_correspondent(nom_poi: str, nom_prospect: str) -> bool`

- [ ] **Step 1: Write the failing test**

Créer `test_contacts_sources.py` :

```python
# -*- coding: utf-8 -*-
"""Tests des sources de contact. Aucun accès réseau : tout est mocké."""

import unittest

from contacts_sources import (contact_plausible, noms_correspondent,
                              normaliser_nom, normaliser_tel)


class TestNormaliserTel(unittest.TestCase):
    def test_format_international_plus(self):
        self.assertEqual(normaliser_tel("+33 5 56 12 34 56"), "05 56 12 34 56")

    def test_format_international_00(self):
        self.assertEqual(normaliser_tel("0033556123456"), "05 56 12 34 56")

    def test_format_national_avec_points(self):
        self.assertEqual(normaliser_tel("05.56.12.34.56"), "05 56 12 34 56")

    def test_trop_court_rejete(self):
        self.assertEqual(normaliser_tel("05 56 12"), "")

    def test_second_chiffre_zero_rejete(self):
        # 00 xx xx xx xx n'est pas un numéro français valide
        self.assertEqual(normaliser_tel("0012345678"), "")

    def test_vide(self):
        self.assertEqual(normaliser_tel(""), "")


class TestContactPlausible(unittest.TestCase):
    def test_code_postal_present(self):
        self.assertTrue(contact_plausible(
            "12 Rue Sainte-Catherine, 33000 Bordeaux, France", "BORDEAUX", "33000"))

    def test_commune_presente_sans_code_postal(self):
        self.assertTrue(contact_plausible(
            "12 Rue Sainte-Catherine, Bordeaux, France", "Bordeaux", ""))

    def test_autre_ville_rejetee(self):
        self.assertFalse(contact_plausible(
            "3 Rue de Rivoli, 75001 Paris, France", "BORDEAUX", "33000"))

    def test_adresse_vide_rejetee(self):
        self.assertFalse(contact_plausible("", "BORDEAUX", "33000"))


class TestNomsCorrespondent(unittest.TestCase):
    def test_identiques_apres_normalisation(self):
        self.assertTrue(noms_correspondent("Pizza Luigi", "PIZZA LUIGI SARL"))

    def test_inclusion(self):
        self.assertTrue(noms_correspondent("Le Bistrot", "LE BISTROT DU COIN"))

    def test_differents(self):
        self.assertFalse(noms_correspondent("Boulangerie Martin", "PIZZA LUIGI"))

    def test_nom_vide(self):
        self.assertFalse(noms_correspondent("", "PIZZA LUIGI"))


class TestNormaliserNom(unittest.TestCase):
    def test_accents_et_forme_juridique_retires(self):
        self.assertEqual(normaliser_nom("Ô PTI SNACK (SAS)"), "optisnack")

    def test_separateur_tiret(self):
        self.assertEqual(normaliser_nom("Pyla Rénovation", "-"), "pyla-renovation")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_contacts_sources -v
```

Expected: FAIL — `ModuleNotFoundError: No module named 'contacts_sources'`

- [ ] **Step 3: Write minimal implementation**

Créer `contacts_sources.py` :

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_contacts_sources -v
```

Expected: PASS — 16 tests OK

- [ ] **Step 5: Retirer les doublons de `veille_prospection.py`**

Dans `veille_prospection.py`, supprimer la définition de `FORMES_JURIDIQUES` (lignes ~78-79) et la fonction `normaliser_nom` (lignes ~660-667), puis ajouter l'import après les imports stdlib (après `from pathlib import Path`) :

```python
from contacts_sources import normaliser_nom
```

**N'importer que `normaliser_nom`.** Vérifié dans le source : `FORMES_JURIDIQUES` n'est utilisé qu'à la ligne 666, à l'intérieur de `normaliser_nom` lui-même — qui part dans le nouveau module. Le réimporter dans `veille_prospection.py` serait un import mort. `normaliser_nom` reste en revanche utilisé par `variantes_domaine` (ligne 679) et `site_plausible` (lignes 696-697), qui ne bougent pas.

Cette ligne d'import sera étendue à la Task 6, quand `chercher_places`, `chercher_osm` et `charger_cle_places` seront réellement utilisés. Ne pas importer à ce stade une fonction qui n'existe pas encore : le script casserait.

- [ ] **Step 6: Vérifier que le script principal fonctionne toujours**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -c "import veille_prospection as v; print(v.normaliser_nom('Ô PTI SNACK (SAS)')); print(v.site_plausible('<p>33200 Bordeaux</p>', {'commune':'BORDEAUX','adresse_siege':'X 33200 BORDEAUX'}))"
```

Expected: affiche `optisnack` puis `True` — la fonction déplacée reste bien câblée à ses appelants d'origine

- [ ] **Step 7: Commit**

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git add contacts_sources.py test_contacts_sources.py veille_prospection.py && git commit -m "Ajoute contacts_sources.py : normalisation et garde-fous anti-homonyme"
```

---

### Task 2: Source Google Places

**Files:**
- Modify: `contacts_sources.py` (ajout du transport JSON et de `chercher_places`)
- Modify: `test_contacts_sources.py` (ajout des tests Places)

**Interfaces:**
- Consumes: `contact_plausible()`, `normaliser_tel()` (Task 1)
- Produces:
  - `charger_cle_places() -> str` — clé, ou `""` si absente
  - `http_post_json(url: str, corps: dict, entetes: dict) -> dict | None`
  - `chercher_places(nom: str, commune: str, code_postal: str, position: tuple | None, cle: str) -> dict` — `{"telephone": str, "site": str}` ou `{}`

- [ ] **Step 1: Write the failing test**

Ajouter à `test_contacts_sources.py`, avant le bloc `if __name__`, et compléter la ligne d'import en tête du fichier :

```python
from contacts_sources import (chercher_places, contact_plausible,
                              noms_correspondent, normaliser_nom, normaliser_tel)
```

```python
class TestChercherPlaces(unittest.TestCase):
    @mock.patch("contacts_sources.http_post_json")
    def test_resultat_plausible_retenu(self, faux_post):
        faux_post.return_value = {"places": [{
            "nationalPhoneNumber": "05 56 12 34 56",
            "formattedAddress": "12 Rue Sainte-Catherine, 33000 Bordeaux, France",
            "websiteUri": "https://exemple.fr"}]}
        res = chercher_places("LE BISTROT", "BORDEAUX", "33000",
                              (44.8378, -0.5792), "CLE")
        self.assertEqual(res["telephone"], "05 56 12 34 56")
        self.assertEqual(res["site"], "https://exemple.fr")

    @mock.patch("contacts_sources.http_post_json")
    def test_homonyme_autre_ville_ecarte(self, faux_post):
        faux_post.return_value = {"places": [{
            "nationalPhoneNumber": "01 42 00 00 00",
            "formattedAddress": "3 Rue de Rivoli, 75001 Paris, France"}]}
        res = chercher_places("LE BISTROT", "BORDEAUX", "33000", None, "CLE")
        self.assertEqual(res, {})

    @mock.patch("contacts_sources.http_post_json")
    def test_biais_geographique_transmis(self, faux_post):
        faux_post.return_value = {"places": []}
        chercher_places("X", "BORDEAUX", "33000", (44.8378, -0.5792), "CLE")
        corps = faux_post.call_args[0][1]
        self.assertEqual(corps["locationBias"]["circle"]["center"]["latitude"], 44.8378)

    @mock.patch("contacts_sources.http_post_json")
    def test_sans_position_pas_de_biais(self, faux_post):
        faux_post.return_value = {"places": []}
        chercher_places("X", "BORDEAUX", "33000", None, "CLE")
        self.assertNotIn("locationBias", faux_post.call_args[0][1])

    @mock.patch("contacts_sources.http_post_json")
    def test_sans_cle_aucun_appel(self, faux_post):
        self.assertEqual(chercher_places("X", "BORDEAUX", "33000", None, ""), {})
        faux_post.assert_not_called()

    @mock.patch("contacts_sources.http_post_json")
    def test_reponse_vide(self, faux_post):
        faux_post.return_value = None
        self.assertEqual(chercher_places("X", "BORDEAUX", "33000", None, "CLE"), {})
```

Ajouter en tête du fichier de test :

```python
from unittest import mock
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_contacts_sources.TestChercherPlaces -v
```

Expected: FAIL — `ImportError: cannot import name 'chercher_places'`

- [ ] **Step 3: Write minimal implementation**

Ajouter à `contacts_sources.py` — les imports en tête deviennent :

```python
import json
import os
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
```

Puis, après les constantes existantes :

```python
PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
PLACES_CLE_PATH = Path(__file__).parent / "google_places_cle.txt"
PLACES_CHAMPS = ("places.nationalPhoneNumber,places.formattedAddress,"
                 "places.websiteUri,places.displayName")
PLACES_RAYON_BIAIS_M = 2000.0   # biais, pas un filtre : Places élargit si besoin
PLACES_MAX_RESULTATS = 3
```

Et les fonctions :

```python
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


def chercher_places(nom, commune, code_postal, position, cle):
    """Téléphone publié sur la fiche Google Business du prospect.

    position (lat, lon) sert de biais géographique : sans elle la requête
    reste purement textuelle, plus exposée aux homonymes — d'où le
    garde-fou contact_plausible() appliqué dans tous les cas."""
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
    for lieu in (data or {}).get("places", []):
        if not contact_plausible(lieu.get("formattedAddress", ""), commune, code_postal):
            continue
        tel = normaliser_tel(lieu.get("nationalPhoneNumber", ""))
        site = lieu.get("websiteUri") or ""
        if tel or site:
            return {"telephone": tel, "site": site}
    return {}
```

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_contacts_sources -v
```

Expected: PASS — 22 tests OK

- [ ] **Step 5: Créer le gabarit de clé**

Créer `google_places_cle.txt` :

```
# Colle ta clé API Google Places sur une ligne vide ci-dessous, puis enregistre.
# (les lignes commençant par # sont ignorées)
#
# Où la trouver : console.cloud.google.com -> APIs & Services -> Credentials
# Activer au préalable l'API "Places API (New)".
# Penser à plafonner le quota dans Quotas & System Limits avant tout rattrapage.
#
# Sans clé, le script fonctionne quand même : seul OpenStreetMap est interrogé.
```

Vérifier qu'il est bien ignoré par git :

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git check-ignore -v google_places_cle.txt
```

Expected: affiche la règle `.gitignore:3:google_places_cle.txt`

- [ ] **Step 6: Commit**

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git add contacts_sources.py test_contacts_sources.py && git commit -m "Ajoute la source Google Places avec biais geographique et garde-fou commune"
```

---

### Task 3: Source OpenStreetMap Overpass

**Files:**
- Modify: `contacts_sources.py`
- Modify: `test_contacts_sources.py`

**Interfaces:**
- Consumes: `noms_correspondent()`, `normaliser_tel()` (Task 1)
- Produces:
  - `http_post_form(url: str, champs: dict) -> dict | None`
  - `chercher_osm(nom: str, position: tuple | None) -> dict` — `{"telephone": str, "site": str}` ou `{}`

- [ ] **Step 1: Write the failing test**

Ajouter à `test_contacts_sources.py` (et ajouter `chercher_osm` à la ligne d'import) :

```python
class TestChercherOsm(unittest.TestCase):
    @mock.patch("contacts_sources.http_post_form")
    def test_poi_correspondant_retenu(self, faux_post):
        faux_post.return_value = {"elements": [
            {"tags": {"name": "Autre Commerce", "phone": "05 11 11 11 11"}},
            {"tags": {"name": "Le Bistrot du Coin", "phone": "+33 5 56 12 34 56",
                      "website": "https://bistrot.fr"}}]}
        res = chercher_osm("LE BISTROT DU COIN", (44.8378, -0.5792))
        self.assertEqual(res["telephone"], "05 56 12 34 56")
        self.assertEqual(res["site"], "https://bistrot.fr")

    @mock.patch("contacts_sources.http_post_form")
    def test_tag_contact_phone_accepte(self, faux_post):
        faux_post.return_value = {"elements": [
            {"tags": {"name": "Pizza Luigi", "contact:phone": "0556123456"}}]}
        res = chercher_osm("PIZZA LUIGI SARL", (44.8378, -0.5792))
        self.assertEqual(res["telephone"], "05 56 12 34 56")

    @mock.patch("contacts_sources.http_post_form")
    def test_aucun_nom_correspondant(self, faux_post):
        faux_post.return_value = {"elements": [
            {"tags": {"name": "Boulangerie Martin", "phone": "05 56 12 34 56"}}]}
        self.assertEqual(chercher_osm("PIZZA LUIGI", (44.8378, -0.5792)), {})

    @mock.patch("contacts_sources.http_post_form")
    def test_sans_position_aucun_appel(self, faux_post):
        self.assertEqual(chercher_osm("PIZZA LUIGI", None), {})
        faux_post.assert_not_called()

    @mock.patch("contacts_sources.http_post_form")
    def test_rayon_present_dans_la_requete(self, faux_post):
        faux_post.return_value = {"elements": []}
        chercher_osm("X", (44.8378, -0.5792))
        requete = faux_post.call_args[0][1]["data"]
        self.assertIn("around:500,44.8378,-0.5792", requete)
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_contacts_sources.TestChercherOsm -v
```

Expected: FAIL — `ImportError: cannot import name 'chercher_osm'`

- [ ] **Step 3: Write minimal implementation**

Ajouter les constantes à `contacts_sources.py` :

```python
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OSM_RAYON_M = 500          # rayon autour d'une adresse déjà vérifiée
OSM_MAX_ELEMENTS = 40
```

Puis les fonctions :

```python
def http_post_form(url, champs, timeout=30):
    """POST form-urlencoded -> dict, ou None si injoignable."""
    data = urllib.parse.urlencode(champs).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "User-Agent": "veille-prospection/1.0 (prospection B2B locale)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def chercher_osm(nom, position):
    """Téléphone d'un POI OpenStreetMap proche de l'adresse du prospect.

    Exige une position exacte : la recherche par rayon de 500 m autour d'une
    adresse déjà vérifiée sert elle-même de garde-fou anti-homonyme, ce qui
    dispense du contrôle de commune appliqué à Places. Un centroïde de
    commune rendrait ce rayon absurde — l'appelant ne doit donc jamais en
    passer un ici."""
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
    data = http_post_form(OVERPASS_URL, {"data": requete})
    for element in (data or {}).get("elements", []):
        tags = element.get("tags") or {}
        if not noms_correspondent(tags.get("name", ""), nom):
            continue
        tel = normaliser_tel(tags.get("phone") or tags.get("contact:phone") or "")
        site = tags.get("website") or tags.get("contact:website") or ""
        if tel or site:
            return {"telephone": tel, "site": site}
    return {}
```

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_contacts_sources -v
```

Expected: PASS — 27 tests OK

- [ ] **Step 5: Commit**

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git add contacts_sources.py test_contacts_sources.py && git commit -m "Ajoute la source OpenStreetMap Overpass par proximite geographique"
```

---

### Task 4: Colonnes de suivi et peuplement à la détection

`suivi.csv` doit transporter l'adresse et les coordonnées, sans quoi le géocodage différé (Task 5) n'a rien à géocoder. Les fichiers existants, dépourvus de ces colonnes, doivent rester lisibles.

**Files:**
- Modify: `veille_prospection.py` (`SUIVI_COLS` ~ligne 68, création des lignes de suivi ~ligne 1117)
- Create: `test_veille_contacts.py`

**Interfaces:**
- Consumes: rien
- Produces: `SUIVI_COLS` étendu de `adresse_siege`, `latitude`, `longitude`, `derniere_recherche_contact`, `tentatives_contact`, `source_contact`

- [ ] **Step 1: Write the failing test**

Créer `test_veille_contacts.py` :

```python
# -*- coding: utf-8 -*-
"""Tests de l'orchestration de recherche de contact (script principal)."""

import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import veille_prospection as v


class TestSuiviColonnes(unittest.TestCase):
    def test_nouvelles_colonnes_presentes(self):
        for colonne in ("adresse_siege", "latitude", "longitude",
                        "derniere_recherche_contact", "tentatives_contact",
                        "source_contact"):
            self.assertIn(colonne, v.SUIVI_COLS)

    def test_colonnes_historiques_conservees(self):
        # L'ordre des colonnes que Frank édite dans Excel ne doit pas bouger.
        self.assertEqual(v.SUIVI_COLS[:13],
                         ["siren", "nom", "commune", "naf", "score", "type_avis",
                          "date_detection", "statut", "telephone", "email",
                          "site", "derniere_repasse", "notes"])


class TestCompatibiliteAscendante(unittest.TestCase):
    def test_ancien_fichier_relu_et_reecrit(self):
        """Un suivi.csv écrit avant ce changement doit rester lisible, et sa
        réécriture doit simplement ajouter les colonnes manquantes vides."""
        with tempfile.TemporaryDirectory() as dossier:
            chemin = Path(dossier) / "suivi.csv"
            anciennes = ["siren", "nom", "commune", "naf", "score", "type_avis",
                         "date_detection", "statut", "telephone", "email",
                         "site", "derniere_repasse", "notes"]
            with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=anciennes, delimiter=";")
                w.writeheader()
                w.writerow({c: "" for c in anciennes} |
                           {"siren": "123456789", "nom": "LE BISTROT",
                            "statut": "a_contacter"})
            with mock.patch.object(v, "SUIVI_PATH", chemin):
                suivi = v.charger_suivi()
                self.assertIn("123456789", suivi)
                self.assertEqual(suivi["123456789"]["nom"], "LE BISTROT")
                v.sauver_suivi(suivi)
                with open(chemin, encoding="utf-8-sig", newline="") as f:
                    relu = list(csv.DictReader(f, delimiter=";"))
            self.assertEqual(relu[0]["latitude"], "")
            self.assertEqual(relu[0]["statut"], "a_contacter")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_veille_contacts -v
```

Expected: FAIL — `AssertionError: 'adresse_siege' not found in [...]`

- [ ] **Step 3: Write minimal implementation**

Dans `veille_prospection.py`, remplacer `SUIVI_COLS` (~ligne 68) par :

```python
SUIVI_COLS = ["siren", "nom", "commune", "naf", "score", "type_avis",
              "date_detection", "statut", "telephone", "email", "site",
              "derniere_repasse", "notes",
              # Recherche de contact avant visite — ajoutées en fin de liste
              # pour ne pas déplacer les colonnes éditées dans Excel.
              "adresse_siege", "latitude", "longitude",
              "derniere_recherche_contact", "tentatives_contact", "source_contact"]
```

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_veille_contacts -v
```

Expected: PASS — 3 tests OK

- [ ] **Step 5: Peupler les nouvelles colonnes à la détection**

Dans `main()`, bloc de création d'une ligne de suivi (~ligne 1117), remplacer le dictionnaire par :

```python
            suivi[p["siren"]] = {
                "siren": p["siren"], "nom": p.get("nom", ""),
                "commune": p.get("commune", ""), "naf": p.get("naf", ""),
                "score": str(p["score"]), "type_avis": p.get("type_avis", ""),
                "date_detection": aujourd_hui, "statut": STATUT_INITIAL, "notes": "",
                "adresse_siege": p.get("adresse_siege") or p.get("adresse_bodacc", ""),
                "latitude": p.get("latitude", ""), "longitude": p.get("longitude", ""),
            }
```

Et dans la branche `if existant:` juste au-dessus, compléter les fiches antérieures à ce changement — ajouter après la mise à jour de `existant["score"]` :

```python
            # Fiches créées avant l'ajout de ces colonnes : on les complète
            # dès qu'on repasse sur le prospect, sans écraser l'existant.
            for champ in ("adresse_siege", "latitude", "longitude"):
                valeur = p.get(champ) or (p.get("adresse_bodacc", "")
                                          if champ == "adresse_siege" else "")
                if valeur and not existant.get(champ):
                    existant[champ] = valeur
```

- [ ] **Step 6: Vérifier la non-régression du script**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" veille_prospection.py --help
```

Expected: l'aide s'affiche sans traceback

- [ ] **Step 7: Commit**

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git add veille_prospection.py test_veille_contacts.py && git commit -m "Etend suivi.csv : adresse, coordonnees et etat de recherche de contact"
```

---

### Task 5: Géocodage différé du backlog

Sans coordonnées, OSM est inutilisable et Places perd son biais. Les 3 910 fiches d'archives n'en ont aucune.

**Files:**
- Modify: `veille_prospection.py` (nouvelle fonction après `geocoder()`, ~ligne 420)
- Modify: `test_veille_contacts.py`

**Interfaces:**
- Consumes: `geocoder()`, `position()` (existants)
- Produces: `geocoder_suivi(candidats: list[dict], pause: float = 0.1) -> int` — nombre de fiches géocodées précisément

- [ ] **Step 1: Write the failing test**

Ajouter à `test_veille_contacts.py` :

```python
class TestGeocoderSuivi(unittest.TestCase):
    @mock.patch.object(v, "geocoder")
    def test_adresse_resolue_est_persistee(self, faux_geo):
        faux_geo.return_value = (44.8378, -0.5792)
        lignes = [{"adresse_siege": "2 RUE GAMBETTA 33200 BORDEAUX",
                   "commune": "BORDEAUX"}]
        n = v.geocoder_suivi(lignes, pause=0)
        self.assertEqual(n, 1)
        self.assertEqual(lignes[0]["latitude"], 44.8378)
        self.assertEqual(lignes[0]["longitude"], -0.5792)

    @mock.patch.object(v, "geocoder")
    def test_fiche_deja_geocodee_ignoree(self, faux_geo):
        lignes = [{"adresse_siege": "X", "latitude": "44.8", "longitude": "-0.5"}]
        self.assertEqual(v.geocoder_suivi(lignes, pause=0), 0)
        faux_geo.assert_not_called()

    @mock.patch.object(v, "geocoder")
    def test_repli_commune_non_persiste(self, faux_geo):
        """Une adresse non résolue retombe sur le centroïde de commune, qui
        sert de biais Places en mémoire mais n'est JAMAIS écrit dans
        latitude/longitude — sinon OSM l'utiliserait comme position de local."""
        faux_geo.side_effect = [None, (44.8378, -0.5792)]
        lignes = [{"adresse_siege": "ADRESSE ILLISIBLE", "commune": "BORDEAUX"}]
        n = v.geocoder_suivi(lignes, pause=0)
        self.assertEqual(n, 0)
        self.assertNotIn("latitude", lignes[0])
        self.assertEqual(lignes[0]["_biais_approx"], (44.8378, -0.5792))

    @mock.patch.object(v, "geocoder")
    def test_sans_adresse_ni_commune(self, faux_geo):
        faux_geo.return_value = None
        lignes = [{"adresse_siege": "", "commune": ""}]
        self.assertEqual(v.geocoder_suivi(lignes, pause=0), 0)
        faux_geo.assert_not_called()
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_veille_contacts.TestGeocoderSuivi -v
```

Expected: FAIL — `AttributeError: module 'veille_prospection' has no attribute 'geocoder_suivi'`

- [ ] **Step 3: Write minimal implementation**

Ajouter dans `veille_prospection.py`, juste après la fonction `geocoder()` :

```python
def geocoder_suivi(candidats, pause=0.1):
    """Renseigne latitude/longitude des fiches de suivi qui n'en ont pas.

    Nécessaire avant toute recherche de contact sur un backlog : une collecte
    lancée hors mode terrain (ni --rayon ni --centre) n'appelle jamais
    geocoder(), et --max-enrichissement 0 supprime l'autre source de
    coordonnées. Les 3 910 fiches d'archives du 2026-07-27 sont dans ce cas.

    Seule une adresse complète résolue est persistée : latitude/longitude
    signifient toujours 'position du local'. Une commune seule ne donne qu'un
    centroïde, qui peut être à des kilomètres du commerce — il est conservé en
    mémoire sous _biais_approx pour le seul locationBias de Places, jamais
    écrit dans suivi.csv (une exécution ultérieure le prendrait pour une
    position exacte et le passerait au rayon OSM de 500 m).

    Retourne le nombre de fiches géocodées précisément."""
    geocodes = 0
    for ligne in candidats:
        if position(ligne):
            continue
        adresse = (ligne.get("adresse_siege") or "").strip()
        if adresse:
            point = geocoder(adresse)
            if point:
                ligne["latitude"], ligne["longitude"] = point
                geocodes += 1
                time.sleep(pause)
                continue
        commune = (ligne.get("commune") or "").strip()
        if commune:
            point = geocoder(commune)
            if point:
                ligne["_biais_approx"] = point
            time.sleep(pause)
    return geocodes
```

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_veille_contacts -v
```

Expected: PASS — 7 tests OK

- [ ] **Step 5: Commit**

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git add veille_prospection.py test_veille_contacts.py && git commit -m "Ajoute le geocodage differe des fiches de suivi sans coordonnees"
```

---

### Task 6: Orchestration — sélection des candidats et recherche

**Files:**
- Modify: `veille_prospection.py` (constantes en tête, fonctions après `lancer_repasse()` ~ligne 852)
- Modify: `test_veille_contacts.py`

**Interfaces:**
- Consumes: `chercher_places()`, `chercher_osm()` (Tasks 2-3), `position()`, `geocoder_suivi()` (Task 5)
- Produces:
  - `code_postal_de(ligne: dict) -> str`
  - `candidats_recherche_contact(suivi: dict, aujourd_hui: date) -> list[dict]`
  - `rechercher_contacts(candidats, cle_places, mode_rattrapage, plafond, sauvegarde=None) -> list[dict]`

- [ ] **Step 1: Write the failing test**

Ajouter à `test_veille_contacts.py` :

```python
from datetime import date, timedelta


class TestCandidatsRechercheContact(unittest.TestCase):
    def setUp(self):
        self.aujourd_hui = date(2026, 7, 27)

    def _suivi(self, **surcharges):
        base = {"siren": "1", "statut": "a_contacter", "telephone": "", "email": "",
                "tentatives_contact": "", "derniere_recherche_contact": ""}
        base.update(surcharges)
        return {"1": base}

    def test_fiche_neuve_retenue(self):
        res = v.candidats_recherche_contact(self._suivi(), self.aujourd_hui)
        self.assertEqual(len(res), 1)

    def test_statut_travaille_ecarte(self):
        res = v.candidats_recherche_contact(self._suivi(statut="vu"), self.aujourd_hui)
        self.assertEqual(res, [])

    def test_contact_deja_connu_ecarte(self):
        res = v.candidats_recherche_contact(
            self._suivi(telephone="05 56 12 34 56"), self.aujourd_hui)
        self.assertEqual(res, [])

    def test_cooldown_non_ecoule_ecarte(self):
        hier = (self.aujourd_hui - timedelta(days=1)).isoformat()
        res = v.candidats_recherche_contact(
            self._suivi(derniere_recherche_contact=hier), self.aujourd_hui)
        self.assertEqual(res, [])

    def test_cooldown_ecoule_retenu(self):
        vieux = (self.aujourd_hui - timedelta(days=6)).isoformat()
        res = v.candidats_recherche_contact(
            self._suivi(derniere_recherche_contact=vieux), self.aujourd_hui)
        self.assertEqual(len(res), 1)

    def test_tentatives_epuisees_ecarte(self):
        res = v.candidats_recherche_contact(
            self._suivi(tentatives_contact="6"), self.aujourd_hui)
        self.assertEqual(res, [])


class TestRechercherContacts(unittest.TestCase):
    def setUp(self):
        # RECHERCHE_CONTACT_PAUSE vaut 1 s en production : sans ce patch, le
        # test de sauvegarde périodique (100 fiches x 2 sources) durerait
        # plus de trois minutes.
        patcheur = mock.patch.object(v.time, "sleep")
        patcheur.start()
        self.addCleanup(patcheur.stop)

    def _ligne(self):
        return {"siren": "1", "nom": "LE BISTROT", "commune": "BORDEAUX",
                "adresse_siege": "2 RUE GAMBETTA 33200 BORDEAUX",
                "latitude": "44.8378", "longitude": "-0.5792",
                "telephone": "", "email": "", "site": "", "tentatives_contact": ""}

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_flux_quotidien_places_en_premier(self, faux_places, faux_osm):
        faux_places.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        trouves = v.rechercher_contacts([ligne], "CLE", False, 100)
        self.assertEqual(len(trouves), 1)
        self.assertEqual(ligne["telephone"], "05 56 12 34 56")
        self.assertEqual(ligne["source_contact"], "google_places")
        faux_osm.assert_not_called()

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_rattrapage_osm_en_premier(self, faux_places, faux_osm):
        faux_osm.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", True, 100)
        self.assertEqual(ligne["source_contact"], "osm")
        faux_places.assert_not_called()

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_repli_sur_seconde_source(self, faux_places, faux_osm):
        faux_places.return_value = {}
        faux_osm.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", False, 100)
        self.assertEqual(ligne["source_contact"], "osm")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_echec_incremente_les_tentatives(self, faux_places, faux_osm):
        faux_places.return_value, faux_osm.return_value = {}, {}
        ligne = self._ligne()
        trouves = v.rechercher_contacts([ligne], "CLE", False, 100)
        self.assertEqual(trouves, [])
        self.assertEqual(ligne["tentatives_contact"], "1")
        self.assertEqual(ligne["derniere_recherche_contact"],
                         date.today().isoformat())

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_plafond_respecte(self, faux_places, faux_osm):
        faux_places.return_value, faux_osm.return_value = {}, {}
        lignes = [self._ligne() for _ in range(5)]
        v.rechercher_contacts(lignes, "CLE", False, 2)
        traitees = [l for l in lignes if l.get("derniere_recherche_contact")]
        self.assertEqual(len(traitees), 2)

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_sans_cle_places_seul_osm(self, faux_places, faux_osm):
        faux_osm.return_value = {}
        v.rechercher_contacts([self._ligne()], "", False, 100)
        faux_places.assert_not_called()
        faux_osm.assert_called_once()

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_site_existant_non_ecrase(self, faux_places, faux_osm):
        faux_places.return_value = {"telephone": "05 56 12 34 56",
                                    "site": "https://trouve.fr"}
        ligne = self._ligne()
        ligne["site"] = "https://deja-connu.fr"
        v.rechercher_contacts([ligne], "CLE", False, 100)
        self.assertEqual(ligne["site"], "https://deja-connu.fr")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_sauvegarde_periodique(self, faux_places, faux_osm):
        """Un rattrapage de plusieurs milliers de fiches doit persister en
        cours de route : une interruption ne doit pas perdre le travail fait."""
        faux_places.return_value, faux_osm.return_value = {}, {}
        appels = []
        lignes = [self._ligne() for _ in range(100)]
        v.rechercher_contacts(lignes, "CLE", True, 1000,
                              sauvegarde=lambda: appels.append(1))
        self.assertEqual(len(appels), 2)  # tous les 50


class TestCodePostalDe(unittest.TestCase):
    def test_extrait_du_siege(self):
        self.assertEqual(
            v.code_postal_de({"adresse_siege": "2 RUE GAMBETTA 33200 BORDEAUX"}),
            "33200")

    def test_absent(self):
        self.assertEqual(v.code_postal_de({"adresse_siege": "RUE SANS NUMERO"}), "")
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_veille_contacts.TestRechercherContacts -v
```

Expected: FAIL — `AttributeError: module 'veille_prospection' has no attribute 'rechercher_contacts'`

- [ ] **Step 3: Write minimal implementation**

Compléter l'import en tête de `veille_prospection.py` :

```python
from contacts_sources import (charger_cle_places, chercher_osm,
                              chercher_places, normaliser_nom)
```

Ajouter les constantes près de `REPASSE_JOURS_DEFAUT` (~ligne 75) :

```python
# Recherche de contact avant visite (Google Places + OpenStreetMap).
RECHERCHE_CONTACT_COOLDOWN = 5        # jours entre deux tentatives sur une fiche
RECHERCHE_CONTACT_MAX_TENTATIVES = 6  # ~1 mois, puis abandon
RECHERCHE_CONTACT_PLAFOND = 100       # fiches par exécution (défaut du flag)
RECHERCHE_CONTACT_PAUSE = 1.0         # s — Overpass est bénévole et mutualisé
SAUVEGARDE_TOUS_LES = 50              # fiches entre deux écritures de suivi.csv
```

Ajouter les fonctions après `lancer_repasse()` :

```python
def code_postal_de(ligne):
    """Code postal du prospect, extrait de son adresse de siège."""
    m = re.search(r"\b(\d{5})\b", ligne.get("adresse_siege") or "")
    return m.group(1) if m else ""


def candidats_recherche_contact(suivi, aujourd_hui):
    """Fiches éligibles à une recherche de contact.

    Retenues : encore à contacter, sans coordonnées connues, tentatives non
    épuisées, et cooldown écoulé depuis la dernière tentative."""
    candidats = []
    for ligne in suivi.values():
        if (ligne.get("statut") or STATUT_INITIAL) != STATUT_INITIAL:
            continue
        if ligne.get("telephone") or ligne.get("email"):
            continue
        try:
            tentatives = int(ligne.get("tentatives_contact") or 0)
        except ValueError:
            tentatives = 0
        if tentatives >= RECHERCHE_CONTACT_MAX_TENTATIVES:
            continue
        derniere = ligne.get("derniere_recherche_contact") or ""
        if derniere:
            try:
                if (aujourd_hui - date.fromisoformat(derniere)).days < RECHERCHE_CONTACT_COOLDOWN:
                    continue
            except ValueError:
                pass
        candidats.append(ligne)
    return candidats


def rechercher_contacts(candidats, cle_places, mode_rattrapage, plafond,
                        sauvegarde=None):
    """Renseigne telephone / site / source_contact sur les fiches candidates.

    Les dictionnaires de `candidats` sont ceux de suivi.csv : les modifier
    met à jour le suivi directement, d'où l'absence de paramètre `suivi`.

    L'ordre des sources dépend du mode. En flux quotidien, Places d'abord :
    il couvre mieux et le volume est négligeable. En rattrapage, OSM d'abord :
    sur un stock de plusieurs milliers, chaque appel Places évité est du
    budget préservé, et OSM est gratuit et sans plafond.

    plafond = nombre de FICHES traitées (chaque fiche déclenche 1 ou 2 appels
    selon que la première source aboutit).

    sauvegarde = callable optionnel invoqué toutes les SAUVEGARDE_TOUS_LES
    fiches. Indispensable en rattrapage : le traitement dure des heures et
    une interruption ne doit rien faire perdre — les fiches déjà tentées
    sortent ensuite d'elles-mêmes par le cooldown.

    Retourne les fiches devenues joignables."""
    aujourd_hui = date.today().isoformat()
    ordre = ("osm", "google_places") if mode_rattrapage else ("google_places", "osm")
    trouves, traitees = [], 0
    for ligne in candidats:
        if traitees >= plafond:
            print(f"      Plafond de {plafond} fiche(s) atteint — le reste attendra "
                  "la prochaine exécution.")
            break
        pos = position(ligne)
        biais = pos or ligne.get("_biais_approx")
        nom, commune = ligne.get("nom", ""), ligne.get("commune", "")
        cp = code_postal_de(ligne)
        resultat, source = {}, ""
        for src in ordre:
            if src == "google_places":
                if not cle_places:
                    continue
                resultat = chercher_places(nom, commune, cp, biais, cle_places)
            else:
                # pos strict : jamais le centroïde approximatif ici
                resultat = chercher_osm(nom, pos)
            if resultat:
                source = src
                break
            time.sleep(RECHERCHE_CONTACT_PAUSE)
        traitees += 1
        ligne["derniere_recherche_contact"] = aujourd_hui
        ligne["tentatives_contact"] = str(
            int(ligne.get("tentatives_contact") or 0) + 1)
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
    return trouves
```

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_veille_contacts -v
```

Expected: PASS — 23 tests OK

- [ ] **Step 5: Commit**

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git add veille_prospection.py test_veille_contacts.py && git commit -m "Ajoute l'orchestration de recherche de contact : candidats, modes, cooldown"
```

---

### Task 7: Flags CLI et intégration dans le pipeline

**Files:**
- Modify: `veille_prospection.py` (`main()` : arguments ~ligne 902, branche rattrapage ~ligne 917, appel dans le flux ~ligne 1123)
- Modify: `veille_national.cmd`
- Modify: `test_veille_contacts.py`

**Interfaces:**
- Consumes: `candidats_recherche_contact()`, `rechercher_contacts()`, `geocoder_suivi()`, `charger_cle_places()`
- Produces: `lancer_rattrapage_contacts(args, out, tag) -> int`

- [ ] **Step 1: Write the failing test**

Ajouter à `test_veille_contacts.py` :

```python
class TestFlagsCli(unittest.TestCase):
    def _parse(self, argv):
        with mock.patch("sys.argv", ["veille_prospection.py"] + argv):
            return v.construire_parser().parse_args()

    def test_defaut_recherche_active(self):
        args = self._parse([])
        self.assertFalse(args.sans_recherche_contact)
        self.assertEqual(args.max_recherche_contact, 100)
        self.assertFalse(args.rattrapage_contacts)

    def test_desactivation(self):
        self.assertTrue(self._parse(["--sans-recherche-contact"]).sans_recherche_contact)

    def test_plafond_releve(self):
        args = self._parse(["--max-recherche-contact", "4000"])
        self.assertEqual(args.max_recherche_contact, 4000)

    def test_mode_rattrapage(self):
        self.assertTrue(self._parse(["--rattrapage-contacts"]).rattrapage_contacts)
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_veille_contacts.TestFlagsCli -v
```

Expected: FAIL — `AttributeError: module 'veille_prospection' has no attribute 'construire_parser'`

- [ ] **Step 3: Extraire la construction du parser**

Dans `main()`, la construction du parser est aujourd'hui inline et donc intestable. L'extraire en fonction dédiée, placée juste avant `main()` : déplacer le bloc `ap = argparse.ArgumentParser()` … jusqu'au dernier `ap.add_argument(...)` (avant `args = ap.parse_args()`) dans :

```python
def construire_parser():
    ap = argparse.ArgumentParser()
    # ... tous les ap.add_argument existants, inchangés ...
    return ap
```

Puis, en tête de `main()`, remplacer tout ce bloc par :

```python
def main():
    args = construire_parser().parse_args()
```

- [ ] **Step 4: Ajouter les trois nouveaux arguments**

À la fin de `construire_parser()`, avant `return ap` :

```python
    ap.add_argument("--sans-recherche-contact", action="store_true",
                    help="désactive la recherche de contact (Google Places / OpenStreetMap)")
    ap.add_argument("--max-recherche-contact", type=int, default=RECHERCHE_CONTACT_PLAFOND,
                    help=f"nombre de fiches traitées par exécution (défaut {RECHERCHE_CONTACT_PLAFOND})")
    ap.add_argument("--rattrapage-contacts", action="store_true",
                    help="traite le stock de fiches sans contact du profil, sans collecte")
```

- [ ] **Step 5: Run test to verify it passes**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest test_veille_contacts.TestFlagsCli -v
```

Expected: PASS — 4 tests OK

- [ ] **Step 6: Rendre le nom du fichier de contacts paramétrable**

`export_contacts_trouves()` écrit en dur `contacts_trouves_[DATE].csv`, nom
déjà utilisé par la repasse web. La spec demande `contacts_places_[DATE].csv`
pour cette nouvelle étape — sans quoi les deux sorties s'écraseraient le même
jour. Modifier la signature (~ligne 817) :

```python
def export_contacts_trouves(out, tag, trouves, prefixe="contacts_trouves"):
    """Écrit les prospects devenus joignables.

    prefixe distingue les deux origines : la repasse web garde
    contacts_trouves_[DATE].csv, la recherche Places/OSM écrit
    contacts_places_[DATE].csv."""
    path = out / f"{prefixe}_{tag}.csv"
```

Le reste du corps de la fonction est inchangé.

- [ ] **Step 7: Brancher le mode rattrapage**

Ajouter la fonction juste après `lancer_repasse()` :

```python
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

    cle = charger_cle_places()
    if not cle:
        print("      (pas de clé Google Places : OpenStreetMap seul — colle ta clé "
              f"dans {PLACES_CLE_PATH.name} pour une meilleure couverture)")
    trouves = rechercher_contacts(candidats, cle, True, plafond,
                                  sauvegarde=lambda: sauver_suivi(suivi))
    sauver_suivi(suivi)
    if trouves:
        chemin = export_contacts_trouves(out, tag, trouves,
                                         prefixe="contacts_places")
        print(f"\n      {len(trouves)} contact(s) trouvé(s) -> {chemin}")
    else:
        print("      Aucun contact trouvé cette fois.")
    return len(trouves)
```

Importer `PLACES_CLE_PATH` en complétant la ligne d'import :

```python
from contacts_sources import (PLACES_CLE_PATH, charger_cle_places,
                              chercher_osm, chercher_places, normaliser_nom)
```

Puis brancher la sortie anticipée dans `main()`, juste après le bloc `if args.repasse_seule:` (~ligne 921) :

```python
    if args.rattrapage_contacts:
        out = dossier_exports
        out.mkdir(parents=True, exist_ok=True)
        lancer_rattrapage_contacts(args, out, date.today().isoformat())
        return
```

- [ ] **Step 8: Brancher la recherche dans le flux quotidien**

Dans `main()`, juste avant `if suivi_ok:` (~ligne 1123, avant purge et sauvegarde) :

```python
    # Recherche de contact : avant la sauvegarde et les exports, pour que le
    # téléphone trouvé figure dans la checklist et les tournées du jour même.
    contacts_trouves = []
    if not args.sans_recherche_contact and suivi_ok:
        candidats = candidats_recherche_contact(suivi, date.today())
        if candidats:
            a_traiter = candidats[:args.max_recherche_contact]
            print(f"\n[Contacts] Recherche sur {len(a_traiter)} fiche(s) "
                  f"({len(candidats)} éligible(s))...")
            sans_position = [l for l in a_traiter if not position(l)]
            if sans_position:
                geocoder_suivi(sans_position)
            contacts_trouves = rechercher_contacts(
                a_traiter, charger_cle_places(), False,
                args.max_recherche_contact)

    # Le contact vient d'être écrit dans suivi.csv : le reporter sur les
    # prospects du jour pour qu'il apparaisse dans les exports.
    for p in filtres:
        ligne = suivi.get(p["siren"]) or {}
        p["telephone"] = ligne.get("telephone", "")
        p["email"] = ligne.get("email", "")
```

- [ ] **Step 9: Désactiver la recherche sur le profil national**

Dans `veille_national.cmd`, ajouter `--sans-recherche-contact` à la fin de la ligne de commande :

```
"%PY%" "%SCRIPT%" --profil national --dept FR --jours 10 --horizon 60 --sans-bodacc --entreprises-seules --max-enrichissement 0 --score-min 0 --purge-suivi 180 --sans-recherche-contact
```

- [ ] **Step 10: Vérifier la suite complète et l'aide**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest discover -p "test_*.py" -v
```

Expected: PASS — 54 tests OK

- [ ] **Step 11: Commit**

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git add veille_prospection.py test_veille_contacts.py veille_national.cmd && git commit -m "Branche la recherche de contact : flags CLI, mode rattrapage, flux quotidien"
```

---

### Task 8: Exports et documentation

**Files:**
- Modify: `veille_prospection.py` (colonnes d'export ~ligne 1133, tournées ~ligne 1191)
- Modify: `README.md`

**Interfaces:**
- Consumes: colonnes `telephone` / `email` reportées sur les prospects (Task 7)
- Produces: aucun nouveau symbole

**Note sur les tests de cette task.** Les modifications d'export sont
enfouies dans `main()` et ne sont pas appelables isolément. Plutôt qu'un test
qui inspecterait le texte du source — il vérifierait la présence d'une chaîne
dans un fichier, pas un comportement — la vérification passe par le step 8,
qui exécute le vrai script sur les données réelles et contrôle les CSV
produits. Aucun test unitaire n'est ajouté ici : la suite reste à 54 tests.

- [ ] **Step 1: Ajouter les colonnes aux exports CSV**

Dans `main()`, dans la liste `cols` (~ligne 1133), insérer `"telephone", "email"` juste après `"dirigeants_rne"` :

```python
    cols = ["siret", "siren", "nom", "nom_commercial", "type_avis", "type_creation",
            "jours_avant_ouverture", "date_creation_siren", "date_traitement",
            "naf", "naf_libelle",
            "activite_declaree", "adresse_siege", "adresse_bodacc", "commune",
            "tournee", "distance_km", "dirigeant", "dirigeants_rne",
            "telephone", "email",
            "date_creation", "date_immatriculation",
            "date_parution", "score", "qualite_contact", "recommandation", "statut_suivi",
            "score_detail", "recherche_contact", "annuaire_url", "url_bodacc"]
```

- [ ] **Step 2: Ajouter la colonne aux tournées**

Dans l'écriture de `tournees_[DATE].csv` (~ligne 1191), remplacer l'en-tête et la ligne de données :

```python
        w.writerow(["Tournée", "Étape", "Score", "Entreprise", "Activité",
                    "Adresse", "Distance centre (km)", "Dirigeant",
                    "Téléphone", "Itinéraire Maps"])
```

```python
            for i, p in enumerate(groupe, 1):
                w.writerow([nom if i == 1 else "", i, p["score"], p.get("nom", ""),
                            p.get("naf_libelle") or p.get("naf", ""),
                            p.get("adresse_siege") or p.get("adresse_bodacc", ""),
                            p.get("distance_km", ""),
                            p.get("dirigeant") or p.get("dirigeants_rne", ""),
                            p.get("telephone", ""),
                            lien if i == 1 else ""])
```

- [ ] **Step 3: Exporter les contacts trouvés dans le flux quotidien**

Dans `main()`, juste après `f1 = export(f"extraction_brute_{tag}.csv", filtres)` :

```python
    if contacts_trouves:
        chemin = export_contacts_trouves(out, tag, contacts_trouves,
                                         prefixe="contacts_places")
        print(f"      {len(contacts_trouves)} contact(s) trouvé(s) -> {chemin}")
```

- [ ] **Step 4: Vérifier la non-régression de la suite**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -m unittest discover -p "test_*.py" -v
```

Expected: PASS — 54 tests OK (inchangé : cette task ne modifie que du code d'export non testable unitairement)

- [ ] **Step 5: Repeupler l'archive avec les nouvelles colonnes**

`suivi_resto-na.csv` a été écrit avant la Task 4 : il n'a **ni `adresse_siege`
ni coordonnées**. Un rattrapage lancé en l'état ne géocoderait rien et
n'interrogerait jamais OSM. Relancer la collecte pour peupler ces colonnes —
la déduplication par SIREN évite tout doublon, et `--sans-recherche-contact`
garde cette étape purement préparatoire :

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" veille_prospection.py --profil resto-na --dept 16,17,19,23,24,33,40,47,64,79,86,87 --naf 56.10A,56.10B,56.10C,56.21Z,56.30Z --jours 573 --sans-bodacc --entreprises-seules --max-enrichissement 0 --score-min 0 --sans-recherche-contact --complet
```

Expected: ~4 168 établissements collectés, ~3 910 retenus, environ 1 minute.

Vérifier que l'adresse est bien arrivée dans le suivi :

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -c "import csv;l=list(csv.DictReader(open('suivi_resto-na.csv',encoding='utf-8-sig'),delimiter=';'));print('lignes:',len(l));print('avec adresse:',sum(1 for x in l if x.get('adresse_siege')))"
```

Expected: `avec adresse:` proche du nombre total de lignes

- [ ] **Step 6: Vérifier les colonnes d'export sur les fichiers réellement produits**

C'est la seule vérification des changements de cette task — il n'y a pas de
test unitaire pour du code d'export enfoui dans `main()`. Le step 5 vient de
régénérer les exports du profil `resto-na` : contrôler leurs en-têtes.

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -c "import csv,glob;e=sorted(glob.glob('exports/resto-na/extraction_brute_*.csv'))[-1];t=sorted(glob.glob('exports/resto-na/tournees_*.csv'))[-1];print('extraction:',[c for c in next(csv.reader(open(e,encoding='utf-8-sig'),delimiter=';')) if c in ('telephone','email')]);print('tournees:',[c for c in next(csv.reader(open(t,encoding='utf-8-sig'),delimiter=';')) if c=='Téléphone'])"
```

Expected: `extraction: ['telephone', 'email']` et `tournees: ['Téléphone']`

- [ ] **Step 7: Vérifier la chaîne complète sur un petit échantillon réel**

Run:

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" veille_prospection.py --profil resto-na --rattrapage-contacts --max-recherche-contact 5
```

Expected: géocode 5 adresses via la BAN, interroge OpenStreetMap (Places est sauté faute de clé, avec le message correspondant), écrit `suivi_resto-na.csv` sans erreur.

Vérifier que l'état de recherche est bien persisté :

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" -c "import csv;l=list(csv.DictReader(open('suivi_resto-na.csv',encoding='utf-8-sig'),delimiter=';'));t=[x for x in l if x.get('derniere_recherche_contact')];print('traitees:',len(t));print('geocodees:',sum(1 for x in t if x.get('latitude')));print('tentatives:',[x.get('tentatives_contact') for x in t])"
```

Expected: `traitees: 5`, `geocodees:` entre 1 et 5, et `tentatives:` une liste de cinq `'1'`

- [ ] **Step 8: Documenter dans le README**

Ajouter une section après « Repasse contacts (J+30) » :

````markdown
## Recherche de contact avant visite

La repasse ci-dessus sonde le site web du prospect — inutile pendant les
premières semaines, où l'entreprise n'en a pas encore. Cette étape-ci
interroge deux sources qui, elles, existent tôt : la fiche Google Business
et OpenStreetMap.

Elle tourne automatiquement à chaque collecte, dès la détection, et retente
les fiches restées sans contact tous les 5 jours (6 tentatives maximum).

```bash
# Désactiver (déjà le cas sur le profil national)
python veille_prospection.py --sans-recherche-contact

# Traiter un stock existant sans relancer de collecte
python veille_prospection.py --profil resto-na --rattrapage-contacts --max-recherche-contact 4000
```

| Option | Effet |
|---|---|
| `--sans-recherche-contact` | désactive complètement l'étape |
| `--max-recherche-contact N` | nombre de fiches traitées par exécution (défaut 100) |
| `--rattrapage-contacts` | traite le stock du profil, sans collecte |

**Mode rattrapage.** Sur un backlog de plusieurs milliers de fiches, OSM est
interrogé en premier et Google Places ne traite que ses échecs : OSM est
gratuit et sans plafond, chaque appel Places évité est du budget préservé.
Le traitement géocode d'abord les adresses via la Base Adresse Nationale,
puis persiste `suivi.csv` toutes les 50 fiches — une interruption ne fait
rien perdre, la relance reprend où elle s'était arrêtée.

**Clé Google Places.** À coller dans `google_places_cle.txt` (ou la variable
`GOOGLE_PLACES_API_KEY`). Sans elle, tout fonctionne avec OSM seul, à
couverture réduite — utile pour évaluer l'apport d'OSM avant d'ouvrir un
compte Google Cloud. Attention : contrairement à Sirene, Google exige une
carte bancaire même dans le quota gratuit. **Vérifier l'enveloppe gratuite
mensuelle du SKU Text Search (New) et plafonner le quota dans la console
Google Cloud avant tout rattrapage** — un plafond côté script ne protège pas
d'une boucle involontaire.

**Périmètre.** Seules sont collectées les coordonnées qu'une entreprise a
publiées comme moyen d'être contactée. Pas de scraping LinkedIn/Facebook
(contraire à leurs CGU), pas de numéro personnel de dirigeant, pas de
coordonnée de tiers non prospect.
````

Compléter aussi le tableau de `suivi.csv` dans la section « Suivi et rattrapage » en mentionnant les nouvelles colonnes `telephone`, `source_contact`, `tentatives_contact`.

- [ ] **Step 9: Commit**

```bash
cd "C:/Users/frank/Desktop/veille-siret" && git add veille_prospection.py README.md && git commit -m "Expose telephone et email dans les exports, documente la recherche de contact"
```

---

## Notes d'exécution

**Ordre des tasks.** Les tasks 1→3 construisent le module de sources, 4→6 l'orchestration, 7→8 le branchement et la visibilité. Chaque task laisse le dépôt dans un état où la suite de tests passe et où `veille_prospection.py --help` fonctionne.

**Rattrapage complet des 3 910 fiches.** La Task 8 (steps 7-8) a déjà repeuplé l'archive et validé la chaîne sur 5 fiches. Le passage à l'échelle est ensuite une simple commande — mais à lancer en connaissance de cause :

```bash
cd "C:/Users/frank/Desktop/veille-siret" && "C:/Users/frank/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe" veille_prospection.py --profil resto-na --rattrapage-contacts --max-recherche-contact 4000
```

Trois points avant de l'exécuter :

- **Durée** : plusieurs heures (1 s de pause par source, jusqu'à 2 sources par fiche). Ce n'est pas interactif. Une interruption est sans danger — la relance reprend où elle s'était arrêtée.
- **Sans clé Google Places**, seul OSM répond : c'est le moyen le moins engageant de mesurer le taux de réussite réel avant de décider si Places vaut l'ouverture d'un compte Google Cloud.
- **Avec une clé**, plafonner d'abord le quota dans la console Google Cloud. Le plafond applicatif `--max-recherche-contact` limite les fiches, pas les conséquences d'une erreur de manipulation.

**Attente réaliste sur le taux de réussite.** OSM seul couvrira une minorité des 3 910 fiches — c'est une base communautaire, incomplète sur les commerces récents. Le taux devrait rester nettement meilleur que sur le flux quotidien (ces établissements ont eu des mois pour exister en ligne), mais il ne faut pas attendre un remplissage massif sans Places. Le premier rattrapage sert autant à mesurer qu'à collecter.
