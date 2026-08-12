# Veille SIRET — flux national des immatriculations + prospection terrain

Deux usages, un seul script, des états cloisonnés par `--profil` :

| Veille | Commande | Tâche planifiée |
|---|---|---|
| **Flux national** (analytique) | `veille_national.cmd` | `VeilleFluxNational`, 5 h |
| **Prospection Gironde** (terrain) | `--naf 56.10A,... --rayon 25` | `VeilleProspection`, 6 h |

## Échelle nationale

```bash
# Flux brut exhaustif : toutes les créations d'entreprises de France
python veille_prospection.py --profil national --dept FR --jours 10 \
  --sans-bodacc --entreprises-seules --max-enrichissement 0 --score-min 0 --purge-suivi 180
```

Mesuré le 2026-07-25 : **14 141 créations d'entreprises sur 10 jours, 103 départements,
49 secondes**.

### Collecte incrémentale — `dateDernierTraitementUniteLegale`

**Toute requête de mise à jour passe par `dateDernierTraitementUniteLegale`**, l'horodatage
du dernier mouvement de la fiche dans Sirene. C'est la borne des collectes successives :

```
dateDernierTraitementUniteLegale:[dernière_collecte TO maintenant]
AND dateCreationEtablissement:[...] AND (zone) AND periode(NAF)
```

Le mécanisme est automatique : la première exécution balaie la fenêtre `--jours`, puis
l'horodatage est mémorisé dans `etat_[profil].json` et chaque exécution suivante ne
demande que ce qui a bougé depuis. Mesuré : **82 s pour le balayage initial, 1 s en
incrémental**.

Pourquoi c'est supérieur à une fenêtre glissante sur la date de création : une entreprise
créée il y a trois semaines mais publiée aujourd'hui **sort du champ** d'une fenêtre de
10 jours — alors que son `dateDernierTraitement` est d'aujourd'hui, donc l'incrémental la
capte. C'est ce qui ferme le dernier trou d'exhaustivité.

Garde-fous :
- L'horodatage n'avance **qu'après une collecte aboutie** : un échec réseau ne fait rien perdre.
- Une collecte sans nouveauté **ne réécrit pas** les exports du jour (pas d'écrasement par des fichiers vides lors d'une relance manuelle).
- `--complet` force un rebalayage intégral, `--depuis AAAA-MM-JJTHH:MM:SS` fixe le point de départ.

### Détecter les entreprises *avant* leur ouverture — `--horizon`

Le dossier est traité **avant** la prise d'effet : une entreprise créée le 24 juillet a été
traitée le 3 juillet. Conséquence exploitable — **11 827 créations futures sont déjà
enregistrées** dans Sirene, dont 229 en restauration rapide.

```bash
python veille_prospection.py --profil national --dept FR --horizon 60
```

Sur un relevé du 26/07 : **4 562 ouvertures à venir**, dont 159 en restauration — des
commerces qui ouvrent dans 1 à 60 jours, que personne ne démarche encore. La colonne
`jours_avant_ouverture` les identifie et le score leur accorde **+15**.

| J avant ouverture | Entreprise | Activité | Commune |
|---|---|---|---|
| J+1 | LES FRANGINS | Restauration rapide | Épinal |
| J+1 | PRIMA RESTO | Restauration traditionnelle | Romilly-sur-Seine |
| J+2 | BOUHAFS EL HANI | Restauration rapide | Alès |

### Exhaustivité et « Day 0 » — le point important

Une entreprise n'apparaît pas dans Sirene le jour de sa création. Relevé réel des
créations visibles le 25/07 :

| Date de création | Visibles au 25/07 |
|---|---|
| J-0 | 202 |
| J-1 | 397 |
| J-3 | 1 148 |
| J-5 | 2 723 |
| J-9 | 1 689 |

Une journée met **7 à 8 jours** à se remplir. Interroger « créées hier » ne capte que
~15 % du flux. L'exhaustivité s'obtient donc par **fenêtre glissante (`--jours 10`) +
déduplication** : `suivi.csv` mémorise chaque SIREN déjà vu, et la checklist ne remonte
que les nouveaux. Chaque entreprise est ainsi captée le jour de son **apparition
publique** — le vrai Day 0 exploitable.

### Options d'échelle

| Option | Effet |
|---|---|
| `--dept FR` | France entière (accepte aussi `33` ou `33,24,40`) |
| `--profil NOM` | cloisonne état et exports : `suivi_NOM.csv`, `exports/NOM/` |
| `--entreprises-seules` | uniquement les SIREN inédits — **exclut ~50 % du flux** : les nouveaux établissements de groupes existants (ex. Lagardère, SIREN de 1981, établissement de 2026) |
| `--sans-bodacc` | Sirene seul ; il couvre déjà toutes les immatriculations, BODACC n'apporte que dirigeants et cessions |
| `--max-enrichissement N` | plafonne les appels à l'API Recherche d'Entreprises (`0` = aucun : les fiches Sirene suffisent en analytique) |
| `--max-bodacc N` | plafond d'avis BODACC par famille |
| `--purge-suivi N` | retire du suivi les prospects jamais traités de plus de N jours (tes lignes annotées et les contacts trouvés sont toujours conservés) |
| `--horizon N` | inclure les créations à venir jusqu'à N jours (voir plus haut) |
| `--complet` | rebalayage intégral, sans tenir compte de l'état incrémental |
| `--depuis D` | forcer le point de départ incrémental |

Le filtre NAF est poussé **dans la requête Sirene** (syntaxe `periode(...)`, obligatoire
pour cette variable historisée) : la restauration nationale passe de ~17 000 à ~260
résultats par semaine, ce qui rend l'échelle nationale tenable.

### Ce que le flux national dit du tissu économique

`statistiques_[DATE].csv` ventile désormais : nouvelles entreprises vs nouveaux
établissements, micro-entrepreneurs vs sociétés, répartition par NAF, par département
et par commune. Sur 10 jours de juillet 2026 : 8 794 nouvelles entreprises, **4 377
micro-entrepreneurs pour 4 423 sociétés**, et **5 293 exclus non-diffusibles (37 %)** —
une part majeure du flux est protégée RGPD et ne doit pas être démarchée.

# Prospection terrain Gironde

Détecte chaque matin les **nouvelles immatriculations d'entreprises** (BODACC) dans le
département cible, les enrichit (NAF, SIRET, adresse, dirigeants), les score et exporte
une checklist de prospection prête pour les appels/mails.

## Lancer

```bash
python veille_prospection.py
```

Options utiles :

```bash
# Restauration uniquement, parutions des 3 derniers jours
python veille_prospection.py --naf 56.10A,56.10B,56.10C,56.30Z --jours 3

# Bâtiment
python veille_prospection.py --naf 43.21A,43.22A,43.32A,43.34Z,41.20A

# Autre département, seuil de score personnalisé
python veille_prospection.py --dept 24 --score-min 60

# Inclure les ventes/cessions de fonds de commerce (repreneurs = prospects chauds)
python veille_prospection.py --naf 56.10A,56.10C --cessions

# Re-lister tous les prospects, y compris ceux déjà traités dans suivi.csv
python veille_prospection.py --tout

# Tournées : ne garder que ce qui est à moins de 25 km de Bordeaux
python veille_prospection.py --naf 56.10A,56.10C --rayon 25

# Centre ailleurs (nom de lieu ou "lat,lon"), tournées plus resserrées
python veille_prospection.py --centre Libourne --rayon 15 --tournee-km 5
```

## Repasse contacts (J+30)

Une société de moins de trois semaines n'a ni site ni fiche en ligne — c'est pourquoi
la colonne contact est souvent vide le jour de la détection. Passé ce délai, la présence
web apparaît. La repasse re-cherche automatiquement les coordonnées des prospects
anciens :

```bash
# Repasse seule (sans collecte BODACC/Sirene)
python veille_prospection.py --repasse-seule

# Repasse après la collecte du matin (déjà dans la tâche planifiée)
python veille_prospection.py --naf 56.10A,56.10C --cessions --repasse

# Abaisser le seuil d'âge (défaut : 21 jours)
python veille_prospection.py --repasse-seule --repasse-jours 14
```

Comment elle procède : à partir du nom (ou de l'enseigne), elle devine les domaines
plausibles — `monentreprise.fr`, `mon-entreprise.fr`, `.com` — sonde la page d'accueil
puis `/contact`, et en extrait email et téléphone français.

**Garde-fou anti-homonyme** : un nom d'enseigne courant tombe souvent sur le site d'une
entreprise du même nom ailleurs en France. Un site n'est retenu que s'il **cite la
commune ou le code postal** du prospect ; sinon il est écarté et signalé. Mieux vaut
aucun contact qu'un mauvais numéro.

Ne sont repassés que les prospects encore au statut `a_contacter`, **sans coordonnées
connues**, et pas déjà sondés dans les 7 derniers jours. Les coordonnées trouvées sont
écrites définitivement dans `suivi.csv` (colonnes `telephone`, `email`, `site`) et
listées dans `contacts_trouves_[DATE].csv`.

## Recherche de contact avant visite

La repasse ci-dessus sonde le site web du prospect — inutile pendant les
premières semaines, où l'entreprise n'en a pas encore. Cette étape-ci
interroge deux sources qui, elles, existent tôt : HERE (Discover) et
OpenStreetMap.

Elle tourne automatiquement à chaque collecte, dès la détection, et retente
les fiches restées sans contact tous les 5 jours (6 tentatives maximum).
Les prospects détectés par l'exécution en cours passent **en tête**, avant le
reste du stock en attente : sinon, dès que celui-ci dépasse le plafond de
`--max-recherche-contact`, ils ne seraient jamais atteints.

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

**Rattrapage surveillé.** Un rattrapage complet sur un gros backlog (resto-na :
environ 3 900 fiches) peut prendre plusieurs heures, largement de quoi
traverser une mise en veille Windows — cause déjà observée de blocages
silencieux (process toujours « vivant » d'après Windows, mais CPU à
l'arrêt). C'est pourquoi `rattrapage_resto_na.cmd` ne lance plus Python
directement : il délègue à `superviser_rattrapage.ps1`, qui surveille le
process, détecte un blocage (CPU quasi nul **et** CSV non modifié depuis un
moment) et le relance automatiquement — jusqu'à 5 relances par heure
glissante, au-delà desquelles il s'arrête et journalise qu'une intervention
manuelle est nécessaire plutôt que de boucler indéfiniment. Le déroulé de la
nuit se journalise dans `superviseur_<profil>.log` (ex.
`superviseur_resto-na.log`, à côté du script, jamais tronqué — accumule tout
l'historique) ; un verrou `superviseur_<profil>.lock` empêche deux
superviseurs concurrents sur le même profil.

**Ordre des sources.** HERE est toujours tenté en premier, y compris en
mode rattrapage : son quota (250 000 requêtes/mois) reste très large face à
un backlog de plusieurs milliers de fiches, alors qu'attendre sur des
miroirs Overpass saturés avant de s'y replier coûtait des heures pour rien
(constaté le 2026-08-06). OSM sert de repli, avec un disjoncteur : après 3
échecs Overpass consécutifs (les 4 miroirs à plat), la source est mise en
pause 5 minutes plutôt que retapée à chaque fiche. Chaque appel réseau est
aussi borné par un délai dur posé depuis un thread séparé, indépendant du
socket sous-jacent — après une mise en veille Windows, le timeout HTTP
normal s'est révélé ne pas toujours suffire à débloquer une connexion
figée (`avec_delai_strict`, `contacts_sources.py`). Le traitement géocode
d'abord les adresses via la Base Adresse Nationale, puis persiste
`suivi.csv` toutes les 50 fiches : une interruption ne coûte au pire que
les fiches traitées depuis la dernière sauvegarde, et la relance reprend
où elle s'était arrêtée.

**Clé HERE (recommandée).** À coller dans `here_cle.txt` (ou la variable
`HERE_API_KEY`). Inscription sur here.com, plan **Freemium : 250 000
transactions/mois gratuites, sans carte bancaire**. Sans clé, cette source
est simplement sautée et OSM seul répond — vérifier tout de même
l'enveloppe gratuite courante sur here.com avant un rattrapage massif, les
conditions des offres gratuites évoluent.

**Google Places — retiré du projet le 2026-08-05.** A fait l'objet d'une
intégration puis d'un retrait complet : le champ `nationalPhoneNumber`,
indispensable à cette fonctionnalité, bascule systématiquement la requête
Places Text Search dans le SKU **"Enterprise"**, facturé sans réel volume
gratuit protecteur à l'usage. Coût constaté : **93,67 € sur ~2 000 fiches
traitées** en quelques jours, malgré un plafond de quota (requêtes/jour)
posé dans la console Google Cloud — un plafond de *volume* ne protège pas
contre un coût par requête non maîtrisé, ce n'est pas la même garantie
qu'un budget de *dépense*. Leçon retenue : pour toute API facturée au SKU,
vérifier le tarif exact du champ nécessaire avant tout traitement en masse,
pas seulement l'existence d'un "quota gratuit" générique. Le code n'est
plus dans le dépôt (retiré le 2026-08-05) ; le réintroduire exigerait de
refaire cette vérification en amont.

**Périmètre.** Seules sont collectées les coordonnées qu'une entreprise a
publiées comme moyen d'être contactée. Pas de scraping LinkedIn/Facebook
(contraire à leurs CGU), pas de numéro personnel de dirigeant, pas de
coordonnée de tiers non prospect.

## Tournées terrain

Chaque exécution produit `tournees_[DATE].csv` : la checklist regroupée
géographiquement, avec pour chaque groupe un **lien Google Maps multi-étapes** prêt à
ouvrir sur le téléphone. Les prospects distants de moins de `--tournee-km` (8 km par
défaut) sont mis dans la même tournée, nommée par sa direction et sa commune
principale (ex. « Sud-Ouest — Canejan »).

| Option | Effet |
|---|---|
| `--rayon N` | écarte les prospects à plus de N km du centre (0 = tout le département) |
| `--centre X` | centre des distances : `Bordeaux`, `Libourne`, ou `44.8378,-0.5792` |
| `--tournee-km N` | rayon de regroupement d'une tournée (défaut 8) |

Les coordonnées viennent de l'API Recherche d'Entreprises ; les adresses sans
coordonnées sont géocodées via la **Base Adresse Nationale** (gratuite, sans clé). Un
prospect dont l'adresse reste introuvable n'est jamais écarté par `--rayon` — il est
conservé et classé « Non géolocalisé ».

## Suivi et rattrapage (fichiers d'état, à côté du script)

- **`suivi.csv`** — mini-CRM : une ligne par prospect détecté. Édite la colonne `statut`
  dans Excel (`a_contacter` / `vu` / `relance` / `client` / `non_interesse`) — tes
  statuts sont préservés à chaque exécution. La checklist quotidienne n'affiche que les
  **nouveaux** prospects et les fiches complétées par rattrapage, jamais ceux déjà traités.
  Colonnes alimentées par la recherche de contact (voir section dédiée) : `telephone`
  (numéro trouvé, toutes sources confondues), `source_contact` (`here` / `osm`)
  et `tentatives_contact` (compteur, 6 maximum avant abandon).
- **`rattrapage.json`** — l'API Recherche d'Entreprises a 2-3 jours de retard sur BODACC :
  les SIREN introuvables le jour J sont re-tentés automatiquement à chaque exécution
  (10 tentatives max). Quand la fiche arrive (NAF, SIRET…), le prospect réapparaît
  complet dans la checklist du jour.

Sortie dans `exports\` : `extraction_brute_[DATE].csv`, `checklist_prioritaire_[DATE].csv`,
`statistiques_[DATE].csv` — séparateur `;`, UTF-8 BOM, s'ouvrent directement dans Excel.
Trier la checklist par colonne `score` décroissant : les 90/100 en premier.

## Sources (gratuites, sans clé API)

| Source | Rôle | Fraîcheur |
|---|---|---|
| **BODACC** (DILA, opendatasoft) | Détection des créations, nom du dirigeant, activité déclarée, greffe | Parution J à J+3 après immatriculation |
| **API Recherche d'Entreprises** (DINUM) | NAF, SIRET siège, adresse INSEE, dirigeants RNE, statut de diffusion | Quotidienne (agrège INSEE + INPI) |

Limite connue : BODACC couvre les immatriculations **RCS** (sociétés + commerçants).
Les micro-entrepreneurs sans immatriculation RCS n'y figurent pas — pour les capter il
faudrait l'API Sirene INSEE (clé gratuite sur portail-api.insee.fr, délai J+2) : le champ
`dateCreationEtablissement` permet alors la requête exhaustive.

## Coordonnées de contact (email / téléphone)

Les colonnes `telephone` et `email` sont désormais alimentées par la recherche de
contact automatique (HERE, OpenStreetMap) — voir « Recherche de
contact avant visite » ci-dessus pour le fonctionnement et les options. Le cadrage
reste strict : seules sont collectées les coordonnées qu'une entreprise a elle-même
publiées comme moyen d'être contactée — pas de scraping de réseaux sociaux, pas de
numéro personnel de dirigeant, pas de coordonnée de tiers.

Quand la recherche ne trouve rien — le cas le plus fréquent dans les premières
semaines, avant que l'entreprise n'ait de présence en ligne — le CSV garde deux
filets : `recherche_contact` (lien Google prérempli « [nom] [ville] contact ») et
`annuaire_url` (fiche annuaire-entreprises.data.gouv.fr). Le porte-à-porte à
l'adresse du siège (colonne `adresse_siege`) reste souvent plus efficace que le
mail sur une entreprise très récente — l'adresse est fiable et le dirigeant y est
généralement présent.

## Règles RGPD appliquées

- Les entreprises au statut de diffusion « P » (non-diffusible) sont **exclues automatiquement**.
- Données utilisées à des fins de prospection B2B uniquement (base légale : intérêt légitime).
- En cas de démarchage par mail : mentionner la source des données et offrir un droit d'opposition.

## Automatisation (chaque matin à 6h)

Planificateur de tâches Windows :

```bash
schtasks /create /tn "VeilleProspection" /tr "python C:\Users\frank\Desktop\veille-siret\veille_prospection.py" /sc daily /st 06:00
```

Cette tâche tourne sans `--profil` : elle alimente `suivi.csv` (profil par
défaut), pas les profils cloisonnés comme `resto-na`. Un rattrapage sur un
profil spécifique (`--profil X --rattrapage-contacts`) n'est donc jamais
lancé automatiquement — il faut l'exécuter à la main, ou créer une tâche
planifiée dédiée si le profil doit tourner en continu.

## Grille de score (0–100)

| Signal | Points |
|---|---|
| Créé il y a moins de 30 jours | +20 |
| Code NAF dans la liste cible (+15 si aucun filtre) | +25 |
| Société (pas entrepreneur individuel) | +10 |
| Dirigeant identifié | +15 |
| Adresse valide | +10 |
| SIRET confirmé par croisement | +10 |
| Activité décrite dans l'avis BODACC | +10 |

Seuil de livraison par défaut : **50/100**. ≥70 → « Appel prioritaire », ≥50 → « Mail first ».
