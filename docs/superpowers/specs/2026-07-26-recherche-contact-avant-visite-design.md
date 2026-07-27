# Recherche de contact avant visite — design

Date : 2026-07-26 (révisée le 2026-07-27)
Statut : en attente de relecture

Révision du 2026-07-27 — ajouts après la collecte d'archives Nouvelle-Aquitaine :
mode rattrapage pour les backlogs volumineux, inversion de l'ordre des sources
dans ce mode, étape préalable de géocodage, et section sur le quota Google Places.

## Problème

Le pipeline `veille_prospection.py` détecte et score les nouvelles créations
d'entreprises, puis les regroupe en tournées de porte-à-porte (`--rayon`,
`--centre`, `--tournee-km`). Le porte-à-porte reste le canal le plus efficace
pour une entreprise toute récente (ni site, ni fiche en ligne dans les
premières semaines).

Le point qui empêche le projet d'être qualitatif : **quand personne n'est
présent au moment du passage** (local fermé, dirigeant absent), il n'existe
aujourd'hui aucun moyen de rappeler ce prospect. La seule coordonnée
disponible avant la visite est un lien de recherche Google (`recherche_contact`)
ou une fiche annuaire (`annuaire_url`) — aucune des deux ne donne un numéro ou
un email exploitable. Le mécanisme existant de repasse contacts
(`repasser_contacts`) ne comble pas ce manque : il devine un nom de domaine et
sonde un site web, mais une entreprise de moins de 3 semaines n'a
généralement pas encore de site (`REPASSE_JOURS_DEFAUT = 21`) — trop tard pour
la relance immédiate après un passage à vide.

Objectif : obtenir un contact (téléphone en priorité) **avant** la visite,
pour pouvoir relancer un prospect absent sans se déplacer une seconde fois à
l'aveugle. Contrainte : rester gratuit, une clé API gratuite (comme Sirene)
est acceptable, un abonnement payant ne l'est pas.

Le besoin se présente sous deux formes, traitées différemment (voir « Deux
modes d'exécution ») : le **flux quotidien** de nouvelles détections, et le
**rattrapage d'un stock existant** — cas apparu avec la collecte d'archives
du 2026-07-27 (3 910 restaurants de Nouvelle-Aquitaine depuis janvier 2025).

**Périmètre des données collectées.** Uniquement des coordonnées que
l'entreprise a elle-même publiées comme moyen d'être contactée : numéro de
la fiche Google Business, tag `phone` OSM, page contact du site. Sont
explicitement exclus — et ne doivent pas être réintroduits : les numéros
personnels de dirigeants extraits de profils sociaux, le scraping de
LinkedIn ou Facebook (contraire à leurs CGU), et les coordonnées de tiers
non prospects (experts-comptables notamment, écartés le 2026-07-27). Sur le
segment visé, le numéro publié par un commerce est de toute façon le plus
souvent celui du dirigeant.

## Sources retenues

Deux sources complémentaires. **L'ordre d'appel dépend du mode** (voir
« Deux modes d'exécution ») : le volume change complètement l'arbitrage.

1. **Google Places API (New)** — beaucoup de commerces (restauration, retail
   — la cible NAF principale) créent leur fiche Google Business avant même
   l'ouverture, plus tôt qu'un site web. Meilleure couverture des deux
   sources. Nécessite une clé API Google Cloud — **différence importante
   avec Sirene : une carte bancaire doit être enregistrée sur le compte
   Google Cloud**, même pour rester dans le quota gratuit. C'est la source
   dont le coût doit être surveillé.
2. **OpenStreetMap Overpass API** — gratuit, sans clé, sans inscription, sans
   plafond de facturation. Couverture plus faible (source communautaire) mais
   fiabilité de correspondance meilleure : la recherche se fait par proximité
   géographique, pas par texte, donc pas de risque d'homonyme. Contrainte
   propre : l'API Overpass est une ressource bénévole mutualisée, à
   interroger avec parcimonie (voir cadence en mode rattrapage).

Aucune source payante (Pages Jaunes, Societe.com, Kompass...) : hors
contrainte budgétaire de Frank.

## Intégration dans le pipeline

Nouvelle fonction `rechercher_contacts_avant_visite(suivi, nouveaux)`,
appelée dans `main()` juste après la section qui ajoute les nouveaux
prospects à `suivi` (juste avant `sauver_suivi(suivi)`, avant l'export des
CSV du jour) — pour que le téléphone trouvé apparaisse dans la checklist et
les tournées du jour même.

Comportement :

- **Prospects nouveaux** (`p["_nouveau"]`) : tentative immédiate, sans
  attendre (contrairement à la repasse site web qui attend 21 jours).
- **Prospects déjà en suivi**, statut `a_contacter`, sans `telephone` ni
  `email` : retentés automatiquement selon un cooldown, même logique de
  parcours que `repasser_contacts` (itération sur `suivi.values()`, tri par
  ancienneté).
- Cooldown entre deux tentatives : 5 jours (plus court que les 7 jours de la
  repasse site web — une fiche Google Business peut apparaître plus vite
  qu'un site).
- Abandon après 6 tentatives (~1 mois), même esprit que
  `RATTRAPAGE_MAX_TENTATIVES` pour Sirene.

Contrôle et désactivation :

- `--sans-recherche-contact` : désactive complètement l'étape. Ajouté à
  `veille_national.cmd` (le profil national n'a pas besoin de contacts, déjà
  `--max-enrichissement 0`).
- `--max-recherche-contact N` (défaut proposé : 100) : plafonne le nombre
  d'appels API par exécution, même famille que `--max-bodacc` /
  `--max-enrichissement`.

## Deux modes d'exécution

Le comportement décrit ci-dessus vise le **flux quotidien** : quelques
dizaines de prospects par jour, tentative immédiate, retentatives espacées.
Un second cas d'usage impose un traitement différent.

**Le cas qui l'a révélé** : une collecte d'archives lancée le 2026-07-27 a
produit **3 910 restaurants de Nouvelle-Aquitaine créés entre le 2025-01-01
et le 2026-07-25** (profil `resto-na`, 12 départements). Avec le plafond de
100 appels par exécution, il faudrait 39 exécutions pour traiter ce stock.

Ces archives sont paradoxalement la **meilleure cible** de la recherche de
contact : un établissement ouvert depuis plusieurs mois a eu le temps de
créer sa fiche Google Business, contrairement à une détection Day 0. Le taux
de réussite y sera nettement supérieur.

| | Flux quotidien | Rattrapage (backlog) |
|---|---|---|
| Volume | ~10-50/exécution | plusieurs milliers |
| Déclenchement | automatique, intégré à la collecte | explicite : `--rattrapage-contacts` |
| Ordre des sources | Places puis OSM | **OSM puis Places** |
| Plafond | `--max-recherche-contact` (100) | `--max-recherche-contact` relevé explicitement |
| Reprise | sans objet | obligatoire (voir ci-dessous) |

### `--rattrapage-contacts`

Nouveau flag, exclusif comme `--repasse-seule` : traite le backlog du profil
courant sans lancer de collecte Sirene/BODACC.

**Inversion de l'ordre des sources.** En rattrapage, OSM est interrogé en
premier et Google Places n'est appelé que sur les échecs. Sur le flux
quotidien l'inverse est préférable (Places couvre mieux, le volume est
négligeable) ; sur un stock de plusieurs milliers, chaque appel Places évité
est du budget préservé. OSM étant gratuit et sans plafond, il absorbe la
première passe.

**Reprise après interruption.** Un traitement de plusieurs milliers de fiches
dure des heures et peut être interrompu (réseau, quota atteint, arrêt
manuel). `derniere_recherche_contact` et `tentatives_contact` étant écrits
dans `suivi.csv` **au fil de l'eau et non en fin de traitement**, une
relance reprend naturellement là où elle s'était arrêtée : les fiches déjà
tentées sont exclues par le cooldown. Corollaire d'implémentation :
sauvegarder `suivi.csv` périodiquement pendant la boucle (toutes les ~50
fiches), pas uniquement à la fin.

**Cadence.** Pause entre appels comme partout ailleurs dans le script
(`time.sleep`). Overpass étant une ressource bénévole mutualisée, viser au
plus ~1 requête/seconde et accepter que le rattrapage de 3 910 fiches prenne
plus d'une heure. Ce n'est pas un traitement interactif.

### Prérequis : géocoder le backlog avant toute recherche

Vérifié sur les données réelles du 2026-07-27 : `suivi_resto-na.csv` **ne
contient aucune coordonnée**. La collecte d'archives a tourné hors mode
terrain (ni `--rayon` ni `--centre`), donc `geocoder()` n'a jamais été
appelé — et `--max-enrichissement 0` a supprimé l'autre source de
coordonnées (`enrichir()`).

Conséquence : sans étape préalable, OSM serait **inutilisable sur tout le
backlog** (il exige des coordonnées) et Places perdrait son `locationBias`.
Le repli « géocoder la commune » mentionné plus bas ne suffit pas ici : un
centroïde de commune peut se trouver à plusieurs kilomètres du local, ce qui
rend le rayon OSM de 500 m sans objet.

Le mode rattrapage doit donc commencer par **géocoder les adresses** via la
BAN (gratuite, sans clé, déjà intégrée par `geocoder()`), puis écrire
`latitude`/`longitude` dans `suivi.csv`.

Faisabilité mesurée : les adresses du backlog sont complètes et normalisées
(`2 RUE PAPUCIE 24200 SARLAT-LA-CANEDA`), renseignées pour **3 909 fiches
sur 3 910**. Au rythme actuel de `geocoder()` (~0,1 s), l'opération prend
environ 7 minutes — négligeable. La BAN expose aussi un endpoint CSV de
géocodage en masse, optimisation possible mais non requise.

Les coordonnées ainsi obtenues sont persistées : le géocodage n'est fait
qu'une fois, y compris si le rattrapage est relancé.

## Coût et quota Google Places

Point à valider **avant** d'activer la facturation Google Cloud, parce que
c'est précisément là qu'un projet « gratuit » devient payant.

- Le flux quotidien (quelques dizaines d'appels/jour) reste très en deçà de
  l'enveloppe mensuelle gratuite. Aucun risque.
- Un rattrapage de 3 910 fiches consomme en une fois une part sérieuse de
  cette enveloppe. La stratégie OSM-d'abord vise justement à en absorber une
  partie sans coût.
- **À vérifier auprès de Google avant le premier rattrapage** : le montant
  exact de l'enveloppe gratuite mensuelle pour le SKU Text Search (New), qui
  évolue régulièrement et diffère selon les SKU (Essentials / Pro /
  Enterprise). Ne pas se fier à un chiffre mémorisé.
- **Garde-fou recommandé côté Google Cloud** : plafonner les quotas de l'API
  dans la console (Quotas & System Limits) plutôt que de compter sur le
  plafond applicatif seul. Un plafond côté script ne protège pas d'une
  boucle involontaire ; un plafond côté Google, si.
- `--max-recherche-contact` reste le garde-fou applicatif : en rattrapage,
  le relever explicitement (ex. `--max-recherche-contact 4000`) plutôt que
  de supprimer la limite, pour qu'aucune exécution ne puisse partir sans
  borne.

## Logique de recherche et garde-fous anti-homonyme

### Google Places

- Requête `searchText` (Places API New) avec `"<nom> <commune>"`.
- `locationBias` : cercle centré sur les coordonnées du siège si connues
  (`position(p)`, déjà résolues via `enrichir()` ou géocodage BAN) — réduit
  fortement le risque de faux positifs sur un nom courant.
- Sans coordonnées connues : requête textuelle seule (nom + commune), plus
  risquée mais commune dans le texte de recherche limite déjà le bruit.
- **Garde-fou** avant d'accepter un résultat : la commune ou le code postal
  du prospect doit apparaître dans l'adresse formatée retournée — même
  principe que `site_plausible()` pour la repasse web. Sans correspondance,
  le résultat est écarté (mieux vaut aucun contact qu'un mauvais numéro,
  cohérent avec la politique déjà appliquée au projet).
- Champ recherché en priorité : `nationalPhoneNumber`. Le site web retourné
  par Places est conservé en bonus dans la colonne `site` s'il est vide.

### OpenStreetMap Overpass

- **Flux quotidien** : déclenché en repli, si Google Places ne renvoie rien
  de plausible ou si la clé Places est absente.
- **Mode rattrapage** : interrogé en premier, Places ne traitant que ses
  échecs (voir « Deux modes d'exécution »).
- Nécessite des coordonnées connues (sans coordonnées, cette source est
  sautée). Requête Overpass QL : nœuds/ways avec tag `phone` ou
  `contact:phone` dans un rayon de 500 m autour de `position(p)`.
- Filtre par similarité de nom entre le tag `name` du POI et le nom du
  prospect (même normalisation que `normaliser_nom()`).
- Pas de garde-fou commune nécessaire : la recherche par rayon autour d'une
  adresse déjà vérifiée sert elle-même de garde-fou anti-homonyme.

## Persistance — nouvelles colonnes `suivi.csv`

Ajout à `SUIVI_COLS` :

| Colonne | Rôle |
|---|---|
| `derniere_recherche_contact` | date de la dernière tentative (cooldown) |
| `tentatives_contact` | compteur, pour l'abandon après 6 tentatives |
| `source_contact` | `google_places` / `osm` / `site_web` / vide — traçabilité de la fiabilité du contact |
| `adresse_siege` | adresse complète, nécessaire au géocodage différé |
| `latitude`, `longitude` | coordonnées du siège, résolues une fois puis réutilisées |

**Pourquoi `latitude`/`longitude` doivent être persistées dans `suivi.csv`** :
ces coordonnées existent aujourd'hui uniquement sur le prospect `p` en
mémoire pendant l'exécution qui l'a détecté (via `enrichir()` ou le
géocodage BAN) — `suivi.csv` ne les conserve pas. Or le retry d'un prospect
plusieurs jours après sa détection n'a accès qu'à la ligne `suivi.csv`, pas
au `p` du jour de détection. Sans ces colonnes, un retry perdrait tout biais
géographique (`locationBias` pour Places, rayon pour OSM).

**Pourquoi `adresse_siege` doit y être aussi** : `SUIVI_COLS` ne contient
aujourd'hui aucune adresse (`siren`, `nom`, `commune`, `naf`, `score`,
`type_avis`, `date_detection`, `statut`, `telephone`, `email`, `site`,
`derniere_repasse`, `notes`). Le géocodage différé décrit plus haut serait
donc impossible : il n'aurait que la commune à se mettre sous la dent.
L'adresse existe pourtant bien dans les exports `extraction_brute` — elle
est simplement perdue au passage vers le suivi.

**Repli quand seule la commune est disponible** (fiche antérieure à ce
changement, ou adresse non résolue par la BAN) : géocoder la commune, et
n'utiliser le résultat que pour le `locationBias` de Google Places, jamais
pour le rayon OSM. Un centroïde de commune est un biais de recherche
acceptable ; il n'est pas une position de local, et un rayon de 500 m
autour de lui ne veut rien dire.

**Reprise des 3 910 fiches déjà collectées** : elles n'ont ni adresse ni
coordonnées dans `suivi_resto-na.csv`. Deux voies, à trancher à
l'implémentation — relire l'adresse depuis
`exports/resto-na/extraction_brute_2026-07-27.csv` (rapide, mais dépend d'un
fichier daté), ou relancer la collecte d'archives une fois `adresse_siege`
ajoutée aux colonnes de suivi (plus propre, ~1 minute, et la déduplication
par SIREN évite tout doublon). La seconde est préférable.

Les colonnes `telephone`, `email`, `site` existantes sont réutilisées telles
quelles (mêmes colonnes que la repasse site web). Une fois un contact trouvé
par n'importe quelle source, `repasser_contacts` le voit déjà comme
"coordonnées connues" et ne le retente pas (condition existante `if
ligne.get("telephone") or ligne.get("email")` inchangée).

## Gestion de la clé API Google Places

- Fichier `google_places_cle.txt` à côté du script, même convention que
  `sirene_cle.txt` (1ère ligne utile, lignes `#` ignorées, jamais commité —
  déjà dans `.gitignore`).
- Repli sur la variable d'environnement `GOOGLE_PLACES_API_KEY`.
- Absente : message d'avertissement (même style que pour Sirene manquant),
  Google Places sauté, seul OSM est tenté. Pas de crash. Le mode rattrapage
  reste alors pleinement utilisable, à couverture réduite — c'est même une
  façon d'évaluer l'apport réel d'OSM seul avant d'ouvrir un compte Google
  Cloud.
- Voir « Coût et quota Google Places » pour les garde-fous de facturation.

## Visibilité dans les exports

- `telephone` et `email` ajoutés aux colonnes de
  `checklist_prioritaire_[DATE].csv` et `tournees_[DATE].csv` (aujourd'hui
  seul `suivi.csv` les porte) — le numéro doit être visible directement dans
  le fichier ouvert avant de partir en tournée.
- Nouveau fichier `contacts_places_[DATE].csv`, même format que
  `contacts_trouves_[DATE].csv` (repasse web), listant les contacts trouvés
  par cette nouvelle étape le jour même.

## Hors périmètre

- Aucune source payante.
- **Aucun scraping de LinkedIn ou Facebook** — contraire à leurs CGU, et
  techniquement peu productif (LinkedIn masque les numéros aux non-relations ;
  une page Facebook Business n'expose que le numéro d'entreprise, que Places
  fournit plus proprement).
- **Aucune donnée personnelle de dirigeant** hors de ce que l'entreprise a
  publié comme contact professionnel.
- **Aucune coordonnée de tiers non prospect** (experts-comptables notamment).
  Si un segment tiers devient une cible commerciale, il passe par une
  collecte Sirene normale sur son propre code NAF — pas par le carnet
  d'adresses d'un prospect.
- Pas de changement au mécanisme de repasse site web existant
  (`repasser_contacts`) — les deux coexistent, partagent les mêmes colonnes
  de sortie (`telephone`, `email`, `site`), et un contact trouvé par l'un
  désactive naturellement l'autre.
- Pas de modification du profil national (`veille_national.cmd` désactive
  explicitement la nouvelle étape via `--sans-recherche-contact`).
