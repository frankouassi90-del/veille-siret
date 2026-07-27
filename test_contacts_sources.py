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
