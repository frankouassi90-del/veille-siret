# Recherche de contact avant visite — design

Date : 2026-07-26
Statut : validé, prêt pour plan d'implémentation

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

## Sources retenues

Deux sources complémentaires, dans cet ordre :

1. **Google Places API (New)** — beaucoup de commerces (restauration, retail
   — la cible NAF principale) créent leur fiche Google Business avant même
   l'ouverture, plus tôt qu'un site web. Quota mensuel gratuit largement
   suffisant au volume du projet (dizaines de prospects/jour en profil
   terrain). Nécessite une clé API Google Cloud — **différence importante
   avec Sirene : une carte bancaire doit être enregistrée sur le compte
   Google Cloud**, même pour rester dans le quota gratuit.
2. **OpenStreetMap Overpass API** — repli gratuit sans clé ni inscription,
   utilisé si Google Places ne trouve rien (ou si la clé est absente).
   Couverture plus faible (source communautaire) mais fiabilité de
   correspondance meilleure : la recherche se fait par proximité
   géographique, pas par texte, donc pas de risque d'homonyme.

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

### OpenStreetMap Overpass (repli)

- Déclenché si Google Places ne renvoie rien de plausible, ou si la clé
  Places est absente.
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
| `latitude`, `longitude` | coordonnées du siège, copiées de `p` à la première détection |

**Pourquoi `latitude`/`longitude` doivent être persistées dans `suivi.csv`** :
ces coordonnées existent aujourd'hui uniquement sur le prospect `p` en
mémoire pendant l'exécution qui l'a détecté (via `enrichir()` ou le
géocodage BAN) — `suivi.csv` ne les conserve pas. Or le retry d'un prospect
plusieurs jours après sa détection n'a accès qu'à la ligne `suivi.csv`, pas
au `p` du jour de détection. Sans ces colonnes, un retry perdrait tout biais
géographique (`locationBias` pour Places, rayon pour OSM). Si elles sont
absentes pour une ligne plus ancienne (créée avant ce changement), on
géocode la `commune` via la BAN comme repli — moins précis qu'une adresse
complète mais suffisant pour un biais de recherche.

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
  Google Places sauté, seul OSM est tenté. Pas de crash.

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
- Pas de changement au mécanisme de repasse site web existant
  (`repasser_contacts`) — les deux coexistent, partagent les mêmes colonnes
  de sortie (`telephone`, `email`, `site`), et un contact trouvé par l'un
  désactive naturellement l'autre.
- Pas de modification du profil national (`veille_national.cmd` désactive
  explicitement la nouvelle étape via `--sans-recherche-contact`).
