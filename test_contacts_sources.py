# -*- coding: utf-8 -*-
"""Tests des sources de contact. Aucun accès réseau : tout est mocké."""

import time
import unittest
import urllib.error
from unittest import mock

import contacts_sources as cs
from contacts_sources import (avec_delai_strict, chercher_here, chercher_osm,
                              contact_plausible, http_get_json, http_post_form,
                              interroger_overpass, noms_correspondent,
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

    @mock.patch("contacts_sources.http_post_form")
    def test_aucun_resultat_rend_un_dict_vide(self, faux_post):
        faux_post.return_value = {"elements": []}
        self.assertEqual(chercher_osm("X", (44.8378, -0.5792)), {})

    @mock.patch("contacts_sources.http_post_form")
    def test_source_injoignable_rend_none(self, faux_post):
        faux_post.return_value = None
        self.assertIsNone(chercher_osm("X", (44.8378, -0.5792)))


class TestChercherHere(unittest.TestCase):
    """Même contrat que chercher_places() (mêmes deux garde-fous), source
    HERE Discover : gratuite jusqu'à 250 000 requêtes/mois, sans CB."""

    @mock.patch("contacts_sources.http_get_json")
    def test_resultat_plausible_retenu(self, faux_get):
        faux_get.return_value = {"items": [{
            "title": "Le Bistrot",
            "address": {"label": "12 Rue Sainte-Catherine, 33000 Bordeaux, France"},
            "contacts": [{"phone": [{"value": "+33556123456"}],
                          "www": [{"value": "https://exemple.fr"}]}]}]}
        res = chercher_here("LE BISTROT", "BORDEAUX", "33000",
                            (44.8378, -0.5792), "CLE")
        self.assertEqual(res["telephone"], "05 56 12 34 56")
        self.assertEqual(res["site"], "https://exemple.fr")

    @mock.patch("contacts_sources.http_get_json")
    def test_homonyme_autre_ville_ecarte(self, faux_get):
        faux_get.return_value = {"items": [{
            "title": "Le Bistrot",
            "address": {"label": "3 Rue de Rivoli, 75001 Paris, France"},
            "contacts": [{"phone": [{"value": "0142000000"}]}]}]}
        res = chercher_here("LE BISTROT", "BORDEAUX", "33000",
                            (44.8378, -0.5792), "CLE")
        self.assertEqual(res, {})

    @mock.patch("contacts_sources.http_get_json")
    def test_bon_quartier_mauvais_nom_ecarte(self, faux_get):
        faux_get.return_value = {"items": [{
            "title": "Boulangerie Martin",
            "address": {"label": "8 Cours Victor Hugo, 33000 Bordeaux, France"},
            "contacts": [{"phone": [{"value": "0556999999"}]}]}]}
        res = chercher_here("SARL J. DUPONT", "BORDEAUX", "33000",
                            (44.8378, -0.5792), "CLE")
        self.assertEqual(res, {})

    @mock.patch("contacts_sources.http_get_json")
    def test_sans_titre_ecarte(self, faux_get):
        faux_get.return_value = {"items": [{
            "address": {"label": "12 Rue Sainte-Catherine, 33000 Bordeaux, France"},
            "contacts": [{"phone": [{"value": "0556123456"}]}]}]}
        res = chercher_here("LE BISTROT", "BORDEAUX", "33000",
                            (44.8378, -0.5792), "CLE")
        self.assertEqual(res, {})

    @mock.patch("contacts_sources.http_get_json")
    def test_biais_geographique_transmis(self, faux_get):
        faux_get.return_value = {"items": []}
        chercher_here("X", "BORDEAUX", "33000", (44.8378, -0.5792), "CLE")
        params = faux_get.call_args[0][1]
        self.assertEqual(params["at"], "44.8378,-0.5792")

    @mock.patch("contacts_sources.http_get_json")
    def test_sans_position_aucun_appel(self, faux_get):
        # Sans position ni biais (adresse hors BAN, ex. siège à l'étranger),
        # HERE répond 400 (paramètre at/in requis) — inutile d'appeler,
        # et surtout ce n'est pas une panne (la tentative reste consommée).
        self.assertEqual(chercher_here("X", "BORDEAUX", "33000", None, "CLE"), {})
        faux_get.assert_not_called()

    @mock.patch("contacts_sources.http_get_json")
    def test_sans_cle_aucun_appel(self, faux_get):
        self.assertEqual(chercher_here("X", "BORDEAUX", "33000", None, ""), {})
        faux_get.assert_not_called()

    @mock.patch("contacts_sources.http_get_json")
    def test_aucun_resultat_rend_un_dict_vide(self, faux_get):
        faux_get.return_value = {"items": []}
        self.assertEqual(chercher_here("X", "BORDEAUX", "33000",
                                       (44.8378, -0.5792), "CLE"), {})

    @mock.patch("contacts_sources.http_get_json")
    def test_source_injoignable_rend_none(self, faux_get):
        faux_get.return_value = None
        self.assertIsNone(chercher_here("X", "BORDEAUX", "33000",
                                        (44.8378, -0.5792), "CLE"))


class TestInterrogerOverpass(unittest.TestCase):
    """Bascule entre miroirs publics : un seul (overpass-api.de) rendait la
    voie OSM indisponible dès qu'il rate-limitait, alors que le crédit
    d'essai Google Cloud venait d'expirer et rendait Places indisponible
    aussi — voir mémoire projet du 2026-07-29."""

    @mock.patch("contacts_sources.http_post_form")
    def test_premier_miroir_ok_les_autres_ignores(self, faux_post):
        faux_post.return_value = {"elements": []}
        interroger_overpass("[out:json];")
        self.assertEqual(faux_post.call_count, 1)

    @mock.patch("contacts_sources.http_post_form")
    def test_bascule_sur_le_second_miroir(self, faux_post):
        faux_post.side_effect = [None, {"elements": []}]
        res = interroger_overpass("[out:json];")
        self.assertEqual(faux_post.call_count, 2)
        self.assertEqual(res, {"elements": []})

    @mock.patch("contacts_sources.http_post_form")
    def test_tous_les_miroirs_en_panne_rend_none(self, faux_post):
        faux_post.return_value = None
        self.assertIsNone(interroger_overpass("[out:json];"))
        self.assertEqual(faux_post.call_count, 4)


class TestAvecDelaiStrict(unittest.TestCase):
    """Un urlopen(timeout=N) s'est révélé ne pas toujours respecter son
    propre délai après une mise en veille Windows (connexion 'Established'
    mais process à l'arrêt pendant des heures, constaté le 2026-08-08).
    avec_delai_strict() coupe court depuis l'extérieur, indépendamment du
    socket, quel que soit le comportement réel du timeout HTTP."""

    def test_fonction_rapide_retourne_normalement(self):
        self.assertEqual(avec_delai_strict(lambda: 42, 1), 42)

    def test_fonction_bloquee_abandonnee_au_delai(self):
        def bloque():
            time.sleep(2)
            return "trop tard"
        t0 = time.time()
        resultat = avec_delai_strict(bloque, 0.05)
        dt = time.time() - t0
        self.assertIsNone(resultat)
        self.assertLess(dt, 1)  # bien avant les 2s du blocage simulé

    def test_exception_dans_la_fonction_ne_bloque_pas(self):
        def casse():
            raise ValueError("boom")
        with self.assertRaises(ValueError):
            avec_delai_strict(casse, 1)


class TestHttpGetJsonEtHttpPostFormDelaiStrict(unittest.TestCase):
    """Vérifie que les deux points d'entrée réseau du module sont bien
    câblés sur le disjoncteur dur, pas seulement la fonction générique."""

    @mock.patch("contacts_sources.urllib.request.urlopen")
    def test_http_get_json_urlopen_bloque_est_abandonne(self, faux_open):
        faux_open.side_effect = lambda *a, **k: time.sleep(2)
        with mock.patch.object(cs, "DELAI_STRICT_MARGE", 0.05):
            t0 = time.time()
            resultat = http_get_json("http://exemple", {}, timeout=0.05)
            dt = time.time() - t0
        self.assertIsNone(resultat)
        self.assertLess(dt, 1)

    @mock.patch("contacts_sources.urllib.request.urlopen")
    def test_http_post_form_urlopen_bloque_est_abandonne(self, faux_open):
        faux_open.side_effect = lambda *a, **k: time.sleep(2)
        with mock.patch.object(cs, "DELAI_STRICT_MARGE", 0.05):
            t0 = time.time()
            resultat = http_post_form("http://exemple", {"data": "x"}, timeout=0.05)
            dt = time.time() - t0
        self.assertIsNone(resultat)
        self.assertLess(dt, 1)


class TestHttpPostForm(unittest.TestCase):
    """Overpass est bénévole et mutualisé : un rattrapage de 4 000 fiches se
    fait rate-limiter. Le blocage doit être visible, pas silencieux."""

    def _erreur(self, code):
        return urllib.error.HTTPError("url", code, "erreur", {}, None)

    @mock.patch("contacts_sources.urllib.request.urlopen")
    def test_429_signale_avec_son_code(self, faux_open):
        faux_open.side_effect = self._erreur(429)
        with mock.patch("builtins.print") as faux_print:
            self.assertIsNone(http_post_form("http://exemple", {"data": "x"}))
        sorties = " ".join(str(a) for appel in faux_print.call_args_list
                           for a in appel[0])
        self.assertIn("429", sorties)
        self.assertIn("Overpass", sorties)

    @mock.patch("contacts_sources.urllib.request.urlopen")
    def test_autre_code_http_signale_aussi(self, faux_open):
        faux_open.side_effect = self._erreur(400)
        with mock.patch("builtins.print") as faux_print:
            self.assertIsNone(http_post_form("http://exemple", {"data": "x"}))
        self.assertIn("400", str(faux_print.call_args_list))

    @mock.patch("contacts_sources.urllib.request.urlopen")
    def test_panne_reseau_reste_silencieuse(self, faux_open):
        faux_open.side_effect = TimeoutError("timeout")
        self.assertIsNone(http_post_form("http://exemple", {"data": "x"}))


if __name__ == "__main__":
    unittest.main()
