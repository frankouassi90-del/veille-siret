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
