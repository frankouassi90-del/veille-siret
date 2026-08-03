# -*- coding: utf-8 -*-
"""Tests de l'orchestration de recherche de contact (script principal)."""

import contextlib
import csv
import io
import tempfile
import unittest
from datetime import date, timedelta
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


class TestGeocoderPrecision(unittest.TestCase):
    """La BAN répond presque toujours quelque chose, même à une adresse fausse.
    Distinguer 'position du local' de 'quelque part dans cette commune' est ce
    qui empêche le rayon OSM de 500 m de chercher autour de la mairie."""

    @mock.patch.object(v, "geocoder_detail")
    def test_numero_exact_est_precis(self, faux_detail):
        faux_detail.return_value = (44.8378, -0.5792, "housenumber", 0.93)
        self.assertEqual(v.geocoder_local("2 RUE GAMBETTA 33200 BORDEAUX"),
                         ((44.8378, -0.5792), True))

    @mock.patch.object(v, "geocoder_detail")
    def test_voie_bien_notee_est_precise(self, faux_detail):
        faux_detail.return_value = (44.8378, -0.5792, "street", 0.82)
        self.assertTrue(v.geocoder_local("RUE GAMBETTA 33200 BORDEAUX")[1])

    @mock.patch.object(v, "geocoder_detail")
    def test_centroide_de_commune_rejete(self, faux_detail):
        # Cas réel : 'LE BOURG 33540 SAUVETERRE DE GUYENNE'
        faux_detail.return_value = (44.69, -0.08, "municipality", 0.64)
        point, precis = v.geocoder_local("LE BOURG 33540 SAUVETERRE DE GUYENNE")
        self.assertFalse(precis)
        self.assertEqual(point, (44.69, -0.08))  # exploitable en biais seul

    @mock.patch.object(v, "geocoder_detail")
    def test_voie_sans_rapport_rejetee(self, faux_detail):
        """Cas réel : 'ZZZZ RUE QUI NEXISTE PAS 33000 BORDEAUX' remonte
        'Rue Paul Louis Lande' — type='street' mais score 0.46."""
        faux_detail.return_value = (44.83, -0.57, "street", 0.46)
        self.assertFalse(v.geocoder_local("ZZZZ RUE QUI NEXISTE PAS 33000 BORDEAUX")[1])

    @mock.patch.object(v, "geocoder_detail")
    def test_ban_muette(self, faux_detail):
        faux_detail.return_value = None
        self.assertEqual(v.geocoder_local("X"), (None, False))

    @mock.patch.object(v, "geocoder_detail")
    def test_geocoder_accepte_toujours_le_centroide(self, faux_detail):
        """Contrat inchangé pour resoudre_centre() et le mode terrain : eux
        calculent des distances, un centroïde de commune leur convient."""
        faux_detail.return_value = (44.8378, -0.5792, "municipality", 0.64)
        self.assertEqual(v.geocoder("BORDEAUX"), (44.8378, -0.5792))

    @mock.patch.object(v, "geocoder_detail")
    def test_geocoder_muet_si_ban_muette(self, faux_detail):
        faux_detail.return_value = None
        self.assertIsNone(v.geocoder("X"))


class TestGeocoderSuivi(unittest.TestCase):
    @mock.patch.object(v, "geocoder_detail")
    def test_adresse_resolue_est_persistee(self, faux_detail):
        faux_detail.return_value = (44.8378, -0.5792, "housenumber", 0.93)
        lignes = [{"adresse_siege": "2 RUE GAMBETTA 33200 BORDEAUX",
                   "commune": "BORDEAUX"}]
        n = v.geocoder_suivi(lignes, pause=0)
        self.assertEqual(n, 1)
        self.assertEqual(lignes[0]["latitude"], 44.8378)
        self.assertEqual(lignes[0]["longitude"], -0.5792)

    @mock.patch.object(v, "geocoder_detail")
    def test_fiche_deja_geocodee_ignoree(self, faux_detail):
        lignes = [{"adresse_siege": "X", "latitude": "44.8", "longitude": "-0.5"}]
        self.assertEqual(v.geocoder_suivi(lignes, pause=0), 0)
        faux_detail.assert_not_called()

    @mock.patch.object(v, "geocoder_detail")
    def test_adresse_imprecise_non_persistee(self, faux_detail):
        """Une adresse sans type de voie ('LE BOURG ...') remonte le centroïde
        de la commune. Il sert de biais Places en mémoire mais n'est JAMAIS
        écrit dans latitude/longitude — sinon l'exécution suivante le prendrait
        pour la position du local et OSM chercherait dans 500 m autour de la
        mairie. 180 des 3 914 fiches réelles sont dans ce cas."""
        faux_detail.return_value = (44.69, -0.08, "municipality", 0.64)
        lignes = [{"adresse_siege": "LE BOURG 33540 SAUVETERRE DE GUYENNE",
                   "commune": "SAUVETERRE DE GUYENNE"}]
        n = v.geocoder_suivi(lignes, pause=0)
        self.assertEqual(n, 0)
        self.assertNotIn("latitude", lignes[0])
        self.assertEqual(lignes[0]["_biais_approx"], (44.69, -0.08))
        # Le point approximatif vient de l'adresse : pas de 2e appel BAN.
        self.assertEqual(faux_detail.call_count, 1)

    @mock.patch.object(v, "geocoder_detail")
    def test_voie_sans_rapport_non_persistee(self, faux_detail):
        """Pire cas : une adresse introuvable remonte une rue réelle de la
        bonne commune (score 0.46). Elle ne doit pas devenir la position du
        local, sinon OSM sonde un quartier au hasard et rend son numéro."""
        faux_detail.return_value = (44.83, -0.57, "street", 0.46)
        lignes = [{"adresse_siege": "ZZZZ RUE QUI NEXISTE PAS 33000 BORDEAUX",
                   "commune": "BORDEAUX"}]
        self.assertEqual(v.geocoder_suivi(lignes, pause=0), 0)
        self.assertNotIn("latitude", lignes[0])
        self.assertEqual(lignes[0]["_biais_approx"], (44.83, -0.57))

    @mock.patch.object(v, "geocoder_detail")
    def test_adresse_vide_repli_sur_la_commune(self, faux_detail):
        """Fiche sans adresse mais avec commune : le centroïde communal sert de
        biais, et surtout n'est pas persisté."""
        faux_detail.return_value = (44.8378, -0.5792, "municipality", 0.85)
        lignes = [{"adresse_siege": "", "commune": "BORDEAUX"}]
        n = v.geocoder_suivi(lignes, pause=0)
        self.assertEqual(n, 0)
        self.assertNotIn("latitude", lignes[0])
        self.assertEqual(lignes[0]["_biais_approx"], (44.8378, -0.5792))
        faux_detail.assert_called_once_with("BORDEAUX")

    @mock.patch.object(v, "geocoder_detail")
    def test_ban_muette_sur_l_adresse_repli_sur_la_commune(self, faux_detail):
        faux_detail.side_effect = [None, (44.8378, -0.5792, "municipality", 0.85)]
        lignes = [{"adresse_siege": "ADRESSE ILLISIBLE", "commune": "BORDEAUX"}]
        self.assertEqual(v.geocoder_suivi(lignes, pause=0), 0)
        self.assertEqual(lignes[0]["_biais_approx"], (44.8378, -0.5792))

    @mock.patch.object(v, "geocoder_detail")
    def test_sans_adresse_ni_commune(self, faux_detail):
        faux_detail.return_value = None
        lignes = [{"adresse_siege": "", "commune": ""}]
        self.assertEqual(v.geocoder_suivi(lignes, pause=0), 0)
        faux_detail.assert_not_called()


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


class TestTentativesContactDe(unittest.TestCase):
    """suivi.csv est fait pour être ouvert dans Excel : la lecture du compteur
    doit survivre à ce qu'Excel réécrit."""

    def test_entier(self):
        self.assertEqual(v.tentatives_contact_de({"tentatives_contact": "3"}), 3)

    def test_vide(self):
        self.assertEqual(v.tentatives_contact_de({"tentatives_contact": ""}), 0)

    def test_champ_absent(self):
        self.assertEqual(v.tentatives_contact_de({}), 0)

    def test_decimal_excel(self):
        # Une simple ouverture/enregistrement dans Excel suffit à écrire '2.0'.
        self.assertEqual(v.tentatives_contact_de({"tentatives_contact": "2.0"}), 2)

    def test_decimal_virgule(self):
        self.assertEqual(v.tentatives_contact_de({"tentatives_contact": "2,0"}), 2)

    def test_espaces(self):
        self.assertEqual(v.tentatives_contact_de({"tentatives_contact": " 4 "}), 4)

    def test_illisible(self):
        self.assertEqual(v.tentatives_contact_de({"tentatives_contact": "beaucoup"}), 0)

    def test_negatif_ramene_a_zero(self):
        self.assertEqual(v.tentatives_contact_de({"tentatives_contact": "-3"}), 0)


class TestCompteurNonEntier(unittest.TestCase):
    """Régression : tentatives_contact='2.0' passait le filtre (protégé par
    except ValueError) puis faisait planter rechercher_contacts (conversion
    non protégée), donc toute l'exécution — avant sauver_suivi et avant tous
    les exports."""

    def setUp(self):
        patcheur = mock.patch.object(v.time, "sleep")
        patcheur.start()
        self.addCleanup(patcheur.stop)

    def test_filtre_et_increment_coherents(self):
        suivi = {"1": {"siren": "1", "statut": "a_contacter", "telephone": "",
                       "email": "", "tentatives_contact": "2.0",
                       "derniere_recherche_contact": ""}}
        candidats = v.candidats_recherche_contact(suivi, date(2026, 7, 27))
        self.assertEqual(len(candidats), 1)  # retenue, comme avant
        with mock.patch.object(v, "chercher_places", return_value={}), \
                mock.patch.object(v, "chercher_osm", return_value={}):
            v.rechercher_contacts(candidats, "CLE", "", False, 10)  # ne plante plus
        self.assertEqual(suivi["1"]["tentatives_contact"], "3")

    def test_compteur_decimal_epuise_ecarte(self):
        suivi = {"1": {"siren": "1", "statut": "a_contacter", "telephone": "",
                       "email": "", "tentatives_contact": "6.0",
                       "derniere_recherche_contact": ""}}
        self.assertEqual(v.candidats_recherche_contact(suivi, date(2026, 7, 27)), [])


class TestPrioriteAuxProspectsDuJour(unittest.TestCase):
    """Le backlog réel compte 3 914 fiches pour un plafond de 100 : sans
    priorité explicite, les prospects du jour — ajoutés en fin de dict — ne
    sont jamais atteints. Simulé sur les vraies données, un prospect neuf
    n'était sondé aucun jour sur 60."""

    def _backlog(self, n):
        return {str(i): {"siren": str(i), "statut": "a_contacter",
                         "telephone": "", "email": "", "tentatives_contact": "",
                         "derniere_recherche_contact": ""} for i in range(n)}

    def test_prospect_du_jour_traite_malgre_le_backlog(self):
        suivi = self._backlog(3914)
        suivi["999999999"] = {"siren": "999999999", "statut": "a_contacter",
                              "telephone": "", "email": "",
                              "tentatives_contact": "",
                              "derniere_recherche_contact": ""}
        candidats = v.candidats_recherche_contact(
            suivi, date(2026, 7, 27), {"999999999"})
        self.assertEqual(candidats[0]["siren"], "999999999")
        a_traiter = candidats[:v.RECHERCHE_CONTACT_PLAFOND]
        self.assertIn("999999999", [l["siren"] for l in a_traiter])

    def test_backlog_garde_son_ordre_derriere(self):
        suivi = self._backlog(5)
        suivi["2"]["_du_jour"] = True
        candidats = v.candidats_recherche_contact(suivi, date(2026, 7, 27), {"2"})
        self.assertEqual([l["siren"] for l in candidats],
                         ["2", "0", "1", "3", "4"])

    def test_sans_prioritaires_ordre_inchange(self):
        suivi = self._backlog(4)
        candidats = v.candidats_recherche_contact(suivi, date(2026, 7, 27))
        self.assertEqual([l["siren"] for l in candidats], ["0", "1", "2", "3"])

    def test_prioritaire_deja_contacte_reste_ecarte(self):
        # La priorité ne contourne aucun filtre : elle ne fait que réordonner.
        suivi = self._backlog(2)
        suivi["0"]["telephone"] = "05 56 12 34 56"
        candidats = v.candidats_recherche_contact(suivi, date(2026, 7, 27), {"0"})
        self.assertEqual([l["siren"] for l in candidats], ["1"])


class TestRechercherContacts(unittest.TestCase):
    def setUp(self):
        # RECHERCHE_CONTACT_PAUSE vaut 1 s en production : sans ce patch, le
        # test de sauvegarde périodique (100 fiches x 2 sources) durerait
        # plus de trois minutes.
        patcheur = mock.patch.object(v.time, "sleep")
        self.faux_sleep = patcheur.start()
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
        trouves = v.rechercher_contacts([ligne], "CLE", "", False, 100)
        self.assertEqual(len(trouves), 1)
        self.assertEqual(ligne["telephone"], "05 56 12 34 56")
        self.assertEqual(ligne["source_contact"], "google_places")
        faux_osm.assert_not_called()

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_pause_appliquee_meme_si_succes_immediat(self, faux_places, faux_osm):
        """Avec l'ancien code, time.sleep() était placé DANS la boucle sur les
        sources, après le `if resultat: break` du cas succès : il était donc
        sauté entièrement dès que la première source aboutissait. Sur un
        rattrapage de plusieurs milliers de fiches, chaque série de succès
        consécutifs partait alors en rafale vers Overpass. La pause doit être
        appliquée une fois par fiche traitée, quel que soit le résultat."""
        faux_places.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", "", False, 100)
        self.faux_sleep.assert_called_once_with(v.RECHERCHE_CONTACT_PAUSE)
        faux_osm.assert_not_called()

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_rattrapage_osm_en_premier(self, faux_places, faux_osm):
        faux_osm.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", "", True, 100)
        self.assertEqual(ligne["source_contact"], "osm")
        faux_places.assert_not_called()

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_repli_sur_seconde_source(self, faux_places, faux_osm):
        faux_places.return_value = {}
        faux_osm.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", "", False, 100)
        self.assertEqual(ligne["source_contact"], "osm")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_echec_incremente_les_tentatives(self, faux_places, faux_osm):
        faux_places.return_value, faux_osm.return_value = {}, {}
        ligne = self._ligne()
        trouves = v.rechercher_contacts([ligne], "CLE", "", False, 100)
        self.assertEqual(trouves, [])
        self.assertEqual(ligne["tentatives_contact"], "1")
        self.assertEqual(ligne["derniere_recherche_contact"],
                         date.today().isoformat())

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_plafond_respecte(self, faux_places, faux_osm):
        faux_places.return_value, faux_osm.return_value = {}, {}
        lignes = [self._ligne() for _ in range(5)]
        v.rechercher_contacts(lignes, "CLE", "", False, 2)
        traitees = [l for l in lignes if l.get("derniere_recherche_contact")]
        self.assertEqual(len(traitees), 2)

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_sans_cle_places_seul_osm(self, faux_places, faux_osm):
        faux_osm.return_value = {}
        v.rechercher_contacts([self._ligne()], "", "", False, 100)
        faux_places.assert_not_called()
        faux_osm.assert_called_once()

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_site_existant_non_ecrase(self, faux_places, faux_osm):
        faux_places.return_value = {"telephone": "05 56 12 34 56",
                                    "site": "https://trouve.fr"}
        ligne = self._ligne()
        ligne["site"] = "https://deja-connu.fr"
        v.rechercher_contacts([ligne], "CLE", "", False, 100)
        self.assertEqual(ligne["site"], "https://deja-connu.fr")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_source_injoignable_ne_consomme_pas_de_tentative(self, faux_places, faux_osm):
        """Le scénario vedette de la branche : --rattrapage-contacts sur 4 000
        fiches fait rate-limiter overpass-api.de. Avec l'ancien code, le run
        affichait « Aucun contact trouvé cette fois » ET incrémentait
        tentatives_contact sur les 4 000 fiches : six runs suffisaient à
        épuiser définitivement tout le backlog sans qu'une seule fiche ait été
        réellement sondée."""
        faux_places.return_value, faux_osm.return_value = None, None
        ligne = self._ligne()
        trouves = v.rechercher_contacts([ligne], "CLE", "", True, 100)
        self.assertEqual(trouves, [])
        self.assertEqual(ligne["tentatives_contact"], "")
        self.assertNotIn("derniere_recherche_contact", ligne)

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_une_seule_source_en_panne_suffit(self, faux_places, faux_osm):
        # OSM injoignable, Places muet : la fiche n'a pas été pleinement
        # évaluée, elle garde ses tentatives.
        faux_osm.return_value, faux_places.return_value = None, {}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", "", True, 100)
        self.assertEqual(ligne["tentatives_contact"], "")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_panne_rattrapee_par_l_autre_source(self, faux_places, faux_osm):
        # OSM injoignable mais Places trouve : la tentative est bien comptée.
        faux_osm.return_value = None
        faux_places.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        trouves = v.rechercher_contacts([ligne], "CLE", "", True, 100)
        self.assertEqual(len(trouves), 1)
        self.assertEqual(ligne["tentatives_contact"], "1")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_panne_decompte_quand_meme_le_plafond(self, faux_places, faux_osm):
        # Sinon une panne totale reboucle sur tout le backlog en rafale.
        faux_places.return_value, faux_osm.return_value = None, None
        lignes = [self._ligne() for _ in range(5)]
        v.rechercher_contacts(lignes, "CLE", "", False, 2)
        self.assertEqual(faux_places.call_count, 2)

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_panne_signalee_en_fin_de_run(self, faux_places, faux_osm):
        faux_places.return_value, faux_osm.return_value = None, None
        with mock.patch("builtins.print") as faux_print:
            v.rechercher_contacts([self._ligne()], "CLE", "", False, 100)
        self.assertIn("non évaluée", str(faux_print.call_args_list))

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_sans_position_osm_non_interroge(self, faux_places, faux_osm):
        # chercher_osm exige une position exacte : inutile de l'appeler, et
        # surtout ce n'est pas une panne (la tentative reste consommée).
        faux_places.return_value = {}
        ligne = self._ligne()
        ligne["latitude"], ligne["longitude"] = "", ""
        v.rechercher_contacts([ligne], "CLE", "", False, 100)
        faux_osm.assert_not_called()
        self.assertEqual(ligne["tentatives_contact"], "1")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    def test_sauvegarde_periodique(self, faux_places, faux_osm):
        """Un rattrapage de plusieurs milliers de fiches doit persister en
        cours de route : une interruption ne doit coûter au pire que les
        fiches traitées depuis la dernière sauvegarde."""
        faux_places.return_value, faux_osm.return_value = {}, {}
        appels = []
        lignes = [self._ligne() for _ in range(100)]
        v.rechercher_contacts(lignes, "CLE", "", True, 1000,
                              sauvegarde=lambda: appels.append(1))
        self.assertEqual(len(appels), 2)  # tous les 50

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    @mock.patch.object(v, "chercher_here")
    def test_flux_quotidien_here_en_premier(self, faux_here, faux_places, faux_osm):
        # HERE (Freemium, gratuit sans CB) prend la place que Places occupait
        # seul avant que l'option payante soit mise de côté pour raisons
        # budgétaires — voir mémoire projet.
        faux_here.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        trouves = v.rechercher_contacts([ligne], "CLE", "CLE_HERE", False, 100)
        self.assertEqual(len(trouves), 1)
        self.assertEqual(ligne["source_contact"], "here")
        faux_places.assert_not_called()
        faux_osm.assert_not_called()

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    @mock.patch.object(v, "chercher_here")
    def test_sans_cle_here_source_non_appelee(self, faux_here, faux_places, faux_osm):
        faux_places.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", "", False, 100)
        faux_here.assert_not_called()
        self.assertEqual(ligne["source_contact"], "google_places")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    @mock.patch.object(v, "chercher_here")
    def test_repli_here_vers_places_puis_osm(self, faux_here, faux_places, faux_osm):
        faux_here.return_value = {}
        faux_places.return_value = {}
        faux_osm.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", "CLE_HERE", False, 100)
        self.assertEqual(ligne["source_contact"], "osm")

    @mock.patch.object(v, "chercher_osm")
    @mock.patch.object(v, "chercher_places")
    @mock.patch.object(v, "chercher_here")
    def test_rattrapage_osm_avant_here_avant_places(self, faux_here, faux_places, faux_osm):
        # En rattrapage, OSM (gratuit, sans plafond) reste sondé avant HERE
        # (gratuit mais plafonné) et avant Places (payant).
        faux_osm.return_value = {}
        faux_here.return_value = {"telephone": "05 56 12 34 56", "site": ""}
        ligne = self._ligne()
        v.rechercher_contacts([ligne], "CLE", "CLE_HERE", True, 100)
        self.assertEqual(ligne["source_contact"], "here")
        faux_places.assert_not_called()


class TestCodePostalDe(unittest.TestCase):
    def test_extrait_du_siege(self):
        self.assertEqual(
            v.code_postal_de({"adresse_siege": "2 RUE GAMBETTA 33200 BORDEAUX"}),
            "33200")

    def test_absent(self):
        self.assertEqual(v.code_postal_de({"adresse_siege": "RUE SANS NUMERO"}), "")


class TestExportContactsEtRetourAnticipe(unittest.TestCase):
    """Deuxième exécution du même jour : la collecte ne ramène rien de neuf et
    main() retourne tôt pour ne pas écraser les exports du jour par des
    fichiers vides. La recherche de contact, elle, a bien tourné sur 100
    nouvelles fiches et trouvé des numéros : son export doit exister. Avec
    l'ancien ordre (recherche -> sauvegarde -> return -> export contacts), le
    livrable de la fonctionnalité disparaissait sans un mot."""

    def setUp(self):
        # main() réaffecte ces globales quand --profil est donné : on remet
        # les vraies en place après le test, sinon les suivants écrivent dans
        # un dossier temporaire déjà supprimé.
        for nom in ("SUIVI_PATH", "ETAT_PATH", "RATTRAPAGE_PATH"):
            self.addCleanup(setattr, v, nom, getattr(v, nom))
        patcheur = mock.patch.object(v.time, "sleep")
        patcheur.start()
        self.addCleanup(patcheur.stop)

    def _ecrire_suivi(self, chemin):
        with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=v.SUIVI_COLS, delimiter=";")
            w.writeheader()
            w.writerow({c: "" for c in v.SUIVI_COLS} |
                       {"siren": "123456789", "nom": "LE BISTROT",
                        "commune": "BORDEAUX", "statut": "a_contacter",
                        "date_detection": "2026-07-01",
                        "adresse_siege": "2 RUE GAMBETTA 33200 BORDEAUX",
                        "latitude": "44.8378", "longitude": "-0.5792"})

    def test_contacts_exportes_malgre_le_retour_anticipe(self):
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            tag = date.today().isoformat()
            exports = racine / "exports" / "test"
            exports.mkdir(parents=True)
            # L'export du jour existe déjà : c'est ce qui déclenche le return.
            (exports / f"extraction_brute_{tag}.csv").write_text(
                "deja produit ce matin", encoding="utf-8-sig")
            self._ecrire_suivi(racine / "suivi_test.csv")

            sortie = io.StringIO()
            with mock.patch.object(v, "__file__", str(racine / "veille_prospection.py")), \
                    mock.patch("sys.argv", ["veille_prospection.py", "--profil",
                                            "test", "--sans-bodacc"]), \
                    mock.patch.object(v, "charger_cle_sirene", return_value=""), \
                    mock.patch.object(v, "charger_cle_places", return_value="CLE"), \
                    mock.patch.object(v, "chercher_osm", return_value={}), \
                    mock.patch.object(v, "chercher_places",
                                      return_value={"telephone": "05 56 12 34 56",
                                                    "site": ""}), \
                    contextlib.redirect_stdout(sortie):
                v.main()

            # On est bien passé par le chemin du retour anticipé...
            self.assertIn("exports du jour conservés intacts", sortie.getvalue())
            # ... et l'export des contacts a quand même été écrit.
            export_contacts = exports / f"contacts_places_{tag}.csv"
            self.assertTrue(export_contacts.exists(),
                            "l'export contacts_places du jour a été sauté")
            with open(export_contacts, encoding="utf-8-sig", newline="") as f:
                lignes = list(csv.reader(f, delimiter=";"))
            self.assertEqual(lignes[1][1], "LE BISTROT")
            self.assertEqual(lignes[1][3], "05 56 12 34 56")
            # Le contact est aussi persisté dans le suivi.
            with open(racine / "suivi_test.csv", encoding="utf-8-sig", newline="") as f:
                suivi = list(csv.DictReader(f, delimiter=";"))
            self.assertEqual(suivi[0]["telephone"], "05 56 12 34 56")
            self.assertEqual(suivi[0]["source_contact"], "google_places")

    def test_aucun_contact_aucun_fichier_parasite(self):
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            tag = date.today().isoformat()
            exports = racine / "exports" / "test"
            exports.mkdir(parents=True)
            (exports / f"extraction_brute_{tag}.csv").write_text("x", encoding="utf-8-sig")
            self._ecrire_suivi(racine / "suivi_test.csv")

            with mock.patch.object(v, "__file__", str(racine / "veille_prospection.py")), \
                    mock.patch("sys.argv", ["veille_prospection.py", "--profil",
                                            "test", "--sans-bodacc"]), \
                    mock.patch.object(v, "charger_cle_sirene", return_value=""), \
                    mock.patch.object(v, "charger_cle_places", return_value="CLE"), \
                    mock.patch.object(v, "chercher_osm", return_value={}), \
                    mock.patch.object(v, "chercher_places", return_value={}), \
                    contextlib.redirect_stdout(io.StringIO()):
                v.main()

            self.assertFalse((exports / f"contacts_places_{tag}.csv").exists())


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


if __name__ == "__main__":
    unittest.main()
