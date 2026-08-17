# Changelog

Format libre, entrées les plus récentes en premier. On y note les changements
qui affectent le comportement ou les résultats du pipeline — pas le détail
commit par commit (voir `git log` pour ça).

## 2026-08-12

**Superviseur automatique pour les rattrapages longue durée.** Ajout de
`superviser_rattrapage.ps1`, qui encadre désormais tout lancement
`--rattrapage-contacts` (plusieurs heures, comme le backlog resto-na) : il
détecte un process Python figé (CPU quasi nul **et** CSV non modifié depuis
un moment) et le relance automatiquement (`Stop-Process` puis
`Start-Process`), avec une limite de 5 relances par heure glissante avant
d'abandonner et de journaliser qu'une intervention manuelle est nécessaire.
Un verrou anti-double-lancement (`superviseur_<profil>.lock`) empêche deux
superviseurs concurrents sur le même profil, et un journal persistant
(`superviseur_<profil>.log`, jamais tronqué, accumulé au fil des sessions)
garde l'historique de tous les incidents. `rattrapage_resto_na.cmd` passe
désormais par ce superviseur au lieu de lancer Python directement. Objectif :
ne plus nécessiter de surveillance manuelle nocturne — jusqu'ici assurée à la
main par Claude, relance après relance, dans la nuit du 2026-08-06 au
2026-08-09.

## 2026-08-10

Débogage du rattrapage sur le backlog resto-na (3914 fiches, Nouvelle-Aquitaine),
resté bloqué des heures durant malgré des sources individuellement fonctionnelles.
Quatre correctifs indépendants, chacun confirmé par une relance réelle :

- **Bug d'évaluation** : une fiche n'était marquée « traitée » que si *aucune*
  source n'avait échoué — un simple échec OSM effaçait une réponse HERE propre
  arrivée juste après, quel que soit son contenu. Corrigé : il suffit qu'une
  seule source ait répondu (même sans rien trouver) pour évaluer la fiche.
- **Réordonnancement + disjoncteur OSM** : HERE est tenté en premier même en
  rattrapage (son quota de 250k requêtes/mois est très large face au backlog
  restant) ; OSM gagne un disjoncteur qui le met en pause 300 s après 3 échecs
  Overpass consécutifs, plutôt que de retaper 4 miroirs saturés à chaque fiche.
- **Watchdog réseau à délai dur** (`avec_delai_strict`) : après une mise en
  veille Windows, un `urlopen(timeout=N)` s'est révélé ne pas toujours
  respecter son propre délai (connexion « Established » bloquée des heures).
  Chaque appel HTTP est désormais borné depuis un thread séparé, indépendant
  du socket sous-jacent.
- **Timeouts resserrés** : délai Overpass ramené de 30 s à 10 s (les réponses
  réelles, succès comme échec, tiennent en 1-8 s) ; HERE n'est plus appelé du
  tout sans position ni biais géographique (l'API répond alors 400, pris à
  tort pour une panne réseau — découvert sur une fiche à adresse belge que la
  BAN ne pouvait pas géocoder).

**Résultat : rattrapage resto-na terminé, 3914/3914 fiches traitées, 744
téléphones trouvés (19 %).**

## 2026-08-05

**Retrait complet de Google Places.** Le champ `nationalPhoneNumber`,
indispensable à la recherche de contact, bascule systématiquement la requête
Places Text Search dans le SKU « Enterprise », facturé sans réel volume
gratuit protecteur. Coût constaté : 93,67 € sur ~2000 fiches traitées en
quelques jours, malgré un plafond de quota (requêtes/jour) posé côté Google
Cloud — un plafond de *volume* ne protège pas contre un coût par requête non
maîtrisé. Tout le code Places a été retiré ; la recherche de contact repose
désormais uniquement sur HERE et OpenStreetMap (voir README pour le détail).

## 2026-08-03

Ajout de HERE Discover comme troisième source de recherche de contact
(gratuite jusqu'à 250 000 requêtes/mois, sans CB) — meilleure couverture que
Places seul sur les petits commerces.

## 2026-07-28

Ajout de la recherche automatique de contact avant visite terrain : sources
Google Places et OpenStreetMap Overpass, orchestration (candidats, modes,
cooldown, plafond, sauvegarde périodique), géocodage différé du backlog via
la Base Adresse Nationale, flags CLI (`--rattrapage-contacts`,
`--max-recherche-contact`, `--sans-recherche-contact`), export dédié.
