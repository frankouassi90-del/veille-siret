# -*- coding: utf-8 -*-
"""Tests des sources de contact. Aucun accès réseau : tout est mocké."""

import unittest
import urllib.error
from unittest import mock

from contacts_sources import (chercher_here, chercher_osm, chercher_places,
                              contact_plausible, http_post_form,
                              interroger_overpass, nom_affiche_places,
                              noms_correspondent, normaliser_nom, normaliser_tel)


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


class TestNomAffichePlaces(unittest.TestCase):
    def test_objet_display_name(self):
        # Places (New) : displayName est un objet, le texte est dans .text
        self.assertEqual(
            nom_affiche_places({"displayName": {"text": "Pizza Luigi",
                                                "languageCode": "fr"}}),
            "Pizza Luigi")

    def test_champ_absent(self):
        self.assertEqual(nom_affiche_places({}), "")

    def test_chaine_directe_toleree(self):
        self.assertEqual(nom_affiche_places({"displayName": "Pizza Luigi"}),
                         "Pizza Luigi")


class TestNormaliserNom(unittest.TestCase):
    def test_accents_et_forme_juridique_retires(self):
        self.assertEqual(normaliser_nom("Ô PTI SNACK (SAS)"), "optisnack")

    def test_separateur_tiret(self):
        self.assertEqual(normaliser_nom("Pyla Rénovation", "-"), "pyla-renovation")


class TestChercherPlaces(unittest.TestCase):
    @mock.patch("contacts_sources.http_post_json")
    def test_resultat_plausible_retenu(self, faux_post):
        faux_post.return_value = {"places": [{
            "displayName": {"text": "Le Bistrot", "languageCode": "fr"},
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
            "displayName": {"text": "Le Bistrot"},
            "nationalPhoneNumber": "01 42 00 00 00",
            "formattedAddress": "3 Rue de Rivoli, 75001 Paris, France"}]}
        res = chercher_places("LE BISTROT", "BORDEAUX", "33000", None, "CLE")
        self.assertEqual(res, {})

    @mock.patch("contacts_sources.http_post_json")
    def test_bon_quartier_mauvais_nom_ecarte(self, faux_post):
        """Le cas que le contrôle géographique seul ne voyait pas : le prospect
        n'a pas de fiche Google, Places renvoie jusqu'à 3 commerces de la même
        commune (tous 'plausibles' puisque le locationBias les y a concentrés),
        et le premier voyait son numéro attribué au prospect."""
        faux_post.return_value = {"places": [{
            "displayName": {"text": "Boulangerie Martin"},
            "nationalPhoneNumber": "05 56 99 99 99",
            "formattedAddress": "8 Cours Victor Hugo, 33000 Bordeaux, France"}]}
        res = chercher_places("SARL J. DUPONT", "BORDEAUX", "33000",
                              (44.8378, -0.5792), "CLE")
        self.assertEqual(res, {})

    @mock.patch("contacts_sources.http_post_json")
    def test_bon_nom_choisi_parmi_les_resultats(self, faux_post):
        faux_post.return_value = {"places": [
            {"displayName": {"text": "Boulangerie Martin"},
             "nationalPhoneNumber": "05 56 99 99 99",
             "formattedAddress": "8 Cours Victor Hugo, 33000 Bordeaux, France"},
            {"displayName": {"text": "Pizza Luigi"},
             "nationalPhoneNumber": "05 56 12 34 56",
             "formattedAddress": "12 Rue Sainte-Catherine, 33000 Bordeaux, France"}]}
        res = chercher_places("PIZZA LUIGI SARL", "BORDEAUX", "33000",
                              (44.8378, -0.5792), "CLE")
        self.assertEqual(res["telephone"], "05 56 12 34 56")

    @mock.patch("contacts_sources.http_post_json")
    def test_sans_display_name_ecarte(self, faux_post):
        # Champ absent de la réponse : sans nom à comparer, on n'attribue rien.
        faux_post.return_value = {"places": [{
            "nationalPhoneNumber": "05 56 12 34 56",
            "formattedAddress": "12 Rue Sainte-Catherine, 33000 Bordeaux, France"}]}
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
    def test_aucun_resultat_rend_un_dict_vide(self, faux_post):
        # La source a répondu, elle ne connaît pas ce prospect.
        faux_post.return_value = {"places": []}
        self.assertEqual(chercher_places("X", "BORDEAUX", "33000", None, "CLE"), {})

    @mock.patch("contacts_sources.http_post_json")
    def test_source_injoignable_rend_none(self, faux_post):
        # Panne / quota : distinct de « rien trouvé », l'appelant en tient compte.
        faux_post.return_value = None
        self.assertIsNone(chercher_places("X", "BORDEAUX", "33000", None, "CLE"))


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
        res = chercher_here("LE BISTROT", "BORDEAUX", "33000", None, "CLE")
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
        res = chercher_here("LE BISTROT", "BORDEAUX", "33000", None, "CLE")
        self.assertEqual(res, {})

    @mock.patch("contacts_sources.http_get_json")
    def test_biais_geographique_transmis(self, faux_get):
        faux_get.return_value = {"items": []}
        chercher_here("X", "BORDEAUX", "33000", (44.8378, -0.5792), "CLE")
        params = faux_get.call_args[0][1]
        self.assertEqual(params["at"], "44.8378,-0.5792")

    @mock.patch("contacts_sources.http_get_json")
    def test_sans_position_pas_de_biais(self, faux_get):
        faux_get.return_value = {"items": []}
        chercher_here("X", "BORDEAUX", "33000", None, "CLE")
        self.assertNotIn("at", faux_get.call_args[0][1])

    @mock.patch("contacts_sources.http_get_json")
    def test_sans_cle_aucun_appel(self, faux_get):
        self.assertEqual(chercher_here("X", "BORDEAUX", "33000", None, ""), {})
        faux_get.assert_not_called()

    @mock.patch("contacts_sources.http_get_json")
    def test_aucun_resultat_rend_un_dict_vide(self, faux_get):
        faux_get.return_value = {"items": []}
        self.assertEqual(chercher_here("X", "BORDEAUX", "33000", None, "CLE"), {})

    @mock.patch("contacts_sources.http_get_json")
    def test_source_injoignable_rend_none(self, faux_get):
        faux_get.return_value = None
        self.assertIsNone(chercher_here("X", "BORDEAUX", "33000", None, "CLE"))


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
