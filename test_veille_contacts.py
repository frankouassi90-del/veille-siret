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


class TestCompleterFicheSuivi(unittest.TestCase):
    """completer_fiche_suivi() est le mécanisme qui rétro-remplit les fiches
    existantes (potentiellement des milliers, cf. suivi_resto-na.csv) — une
    régression ici perdrait des données en silence, d'où la couverture dédiée."""

    def test_valeur_absente_completee(self):
        # Cas réel : une fiche créée avant l'ajout de ces colonnes n'a même pas
        # les clés (DictReader ne matérialise que les colonnes du fichier lu).
        existant = {"siren": "123456789", "statut": "a_contacter"}
        p = {"adresse_siege": "12 rue de la Paix, Bordeaux",
             "latitude": 44.84, "longitude": -0.58}
        v.completer_fiche_suivi(existant, p)
        self.assertEqual(existant["adresse_siege"], "12 rue de la Paix, Bordeaux")
        self.assertEqual(existant["latitude"], 44.84)
        self.assertEqual(existant["longitude"], -0.58)

    def test_valeur_deja_presente_jamais_ecrasee(self):
        # Garantie centrale : une donnée déjà en place (issue d'une détection
        # précédente, ou corrigée à la main dans Excel) n'est jamais remplacée.
        existant = {"siren": "123456789", "statut": "vu",
                    "adresse_siege": "ADRESSE DEJA CONNUE",
                    "latitude": "44.0", "longitude": "-0.5"}
        p = {"adresse_siege": "AUTRE ADRESSE", "latitude": 45.0, "longitude": -1.0}
        v.completer_fiche_suivi(existant, p)
        self.assertEqual(existant["adresse_siege"], "ADRESSE DEJA CONNUE")
        self.assertEqual(existant["latitude"], "44.0")
        self.assertEqual(existant["longitude"], "-0.5")

    def test_repli_adresse_bodacc(self):
        # Pas d'adresse_siege côté prospect (API Recherche d'Entreprises muette) :
        # on se rabat sur l'adresse BODACC, seule disponible pour ce SIREN.
        existant = {"siren": "123456789", "statut": "a_contacter", "adresse_siege": ""}
        p = {"adresse_siege": "", "adresse_bodacc": "5 place Pey-Berland, Bordeaux"}
        v.completer_fiche_suivi(existant, p)
        self.assertEqual(existant["adresse_siege"], "5 place Pey-Berland, Bordeaux")

    def test_aucune_donnee_ne_modifie_rien(self):
        existant = {"siren": "123456789", "statut": "a_contacter",
                    "adresse_siege": "", "latitude": "", "longitude": "",
                    "naf": "56.10A", "commune": "BORDEAUX"}
        avant = dict(existant)
        v.completer_fiche_suivi(existant, {})
        self.assertEqual(existant, avant)

    def test_ne_touche_pas_aux_autres_champs(self):
        # statut et naf/commune restent la responsabilité du reste de main() —
        # completer_fiche_suivi ne doit écrire que les 3 champs qui la concernent.
        existant = {"siren": "123456789", "statut": "relance", "naf": "56.10A",
                    "commune": "BORDEAUX", "adresse_siege": "", "latitude": "",
                    "longitude": ""}
        p = {"adresse_siege": "1 rue Test", "latitude": 44.8, "longitude": -0.5,
             "naf": "47.11B", "commune": "MERIGNAC"}
        v.completer_fiche_suivi(existant, p)
        self.assertEqual(existant["statut"], "relance")
        self.assertEqual(existant["naf"], "56.10A")
        self.assertEqual(existant["commune"], "BORDEAUX")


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


if __name__ == "__main__":
    unittest.main()
