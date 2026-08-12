# Superviseur de rattrapage — design

Date : 2026-08-12
Statut : en attente de relecture

## Problème

Le mode `--rattrapage-contacts` traite un stock existant de fiches sans
contact (plusieurs milliers pour un profil comme `resto-na`) — un run peut
durer plusieurs heures. Dans la nuit du 2026-08-06 au 2026-08-09, ce run
s'est bloqué au moins six fois : un appel réseau (`urlopen`) ne respectait
pas son propre `timeout` après une mise en veille Windows, laissant le
process « vivant » (`Responding: True` dans `Get-Process`) mais figé — CPU
quasi nul, connexion TCP en `Established` ou `SynSent` qui ne bouge plus.

Un correctif applicatif existe déjà : `avec_delai_strict()`
(`contacts_sources.py`) borne chaque appel HTTP individuel par un délai dur,
posé depuis un thread séparé et indépendant du socket sous-jacent. Mais rien
ne supervise le **process dans son ensemble** : si le blocage se produit
ailleurs (ou si `avec_delai_strict` lui-même ne suffit pas à débloquer un cas
particulier), le process reste figé indéfiniment. Cette nuit-là, la
détection et la relance (`Stop-Process` puis `Start-Process`) ont été faites
à la main, à chaque contrôle, par Claude — un travail répétitif qui doit
pouvoir se faire tout seul.

## Portée

- Couvre uniquement les lancements **`--rattrapage-contacts`** (runs longs,
  plusieurs milliers de fiches), sur n'importe quel profil — pas seulement
  `resto-na`. Les runs quotidiens courts (tâches planifiées `VeilleProspection`
  6h et `VeilleFluxNational` 5h, préexistantes et fonctionnelles) restent hors
  périmètre : ils n'ont jamais montré ce blocage, et sont déjà couverts par
  leur propre tâche planifiée.
- Le superviseur démarre **avec** le rattrapage qu'il surveille (un seul
  geste, comme aujourd'hui) — pas besoin de survivre à un redémarrage de la
  machine, puisque le rattrapage lui-même n'y survit pas non plus. Écarte donc
  le besoin de résoudre la fiabilité de Task Scheduler pour ce projet (constatée
  non fiable depuis une session Claude Code cette même nuit — tâches enregistrées
  avec succès mais qui ne se déclenchent jamais ni ne produisent d'effet).
- Notification : **aucune**. Le superviseur agit et journalise en silence ;
  Frank consulte le journal quand il le souhaite. Explicitement écarté : une
  page/dashboard web (artifact) pour visualiser l'état — un artifact tourne
  côté serveur claude.ai et n'a aucun accès au filesystem ni aux process
  Windows locaux ; seul un script local peut inspecter/tuer/relancer un
  process. Un simple fichier journal texte suffit.

## Conception

### Architecture

Un nouveau script `superviser_rattrapage.ps1`, générique par profil :

```powershell
superviser_rattrapage.ps1 -Profil resto-na -Plafond 4000
```

Il connaît en interne le chemin de l'interpréteur Python
(`C:\Users\frank\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe`)
et de `veille_prospection.py` (comme le fait déjà `rattrapage_resto_na.cmd`),
construit la commande `--profil <Profil> --rattrapage-contacts
--max-recherche-contact <Plafond>`, et gère tout le cycle de vie : lancement,
surveillance, relance, arrêt.

`rattrapage_resto_na.cmd` est modifié pour appeler ce script au lieu de lancer
Python directement — le geste de Frank (double-clic) ne change pas. Le même
script sert de base à un futur `rattrapage_<profil>.cmd` pour un autre profil,
sans dupliquer la logique de surveillance.

### Paramètres

| Paramètre | Valeur | Origine |
|---|---|---|
| Intervalle entre vérifications | 5 min | Fréquent sans être coûteux — script local, pas d'appel LLM |
| Fenêtre de mesure du delta CPU | 20 s | Méthode qui a détecté fiablement les blocages cette nuit |
| Seuil de « figé » | CPU quasi nul **et** CSV non modifié depuis 15 min | Les deux signaux ensemble évitent un faux positif sur un simple appel réseau lent mais sain |
| Délai de grâce après (re)lancement | 5 min | Laisse le temps au géocodage préalable et à sa sauvegarde de s'exécuter avant la première vérification |
| Limite de relances | 5 en fenêtre glissante d'1h | Au-delà, ce n'est plus un blocage réseau ponctuel mais autre chose (clé expirée, script cassé) qui mérite un regard humain |

### Boucle de surveillance

À chaque vérification (après le délai de grâce initial) :

1. **Le process tourne-t-il encore ?** Non → le superviseur s'arrête aussi
   (inutile de relancer un run déjà terminé, qu'il ait fini normalement ou
   planté). Il lit `traitées`/`avec_tel` dans le CSV du profil et journalise
   le bilan final avant de sortir.
2. **Est-il figé ?** Delta CPU sur 20 s + mtime du CSV, selon les seuils
   ci-dessus.
3. **S'il est figé** → `Stop-Process` puis `Start-Process`, comme fait
   manuellement cette nuit. Incrémente le compteur de relances (fenêtre
   glissante 1h). Au-delà de 5, le superviseur s'arrête et journalise un
   message explicite (« 5 relances en moins d'1h — arrêt du superviseur,
   intervention manuelle nécessaire ») plutôt que de boucler indéfiniment.

Le superviseur ne se termine donc que dans deux cas : le run est allé au bout
tout seul, ou la situation est jugée trop dégradée pour continuer sans un
humain — jamais silencieusement au milieu.

### Journalisation

`superviseur_<profil>.log` (ex. `superviseur_resto-na.log`), distinct de
`rattrapage_resto_na_log.txt` (qui continue d'exister tel quel, régénéré à
chaque lancement). Contrairement à celui-ci, le journal du superviseur
**s'accumule** au fil des sessions (append, jamais tronqué) : Frank garde un
historique de tous les incidents dans le temps. Une ligne horodatée par
événement : démarrage, blocage détecté + relance, arrêt normal avec bilan
final, ou abandon après trop de relances.

### Intégration avec l'existant

`rattrapage_resto_na.cmd` change une ligne : il appelle
`superviser_rattrapage.ps1 -Profil resto-na -Plafond 4000` au lieu de lancer
`veille_prospection.py` directement. Le script redirige lui-même la sortie du
processus Python vers `rattrapage_<profil>_log.txt` (`rattrapage_resto_na_log.txt`
pour ce profil précisément, en gardant le nom de fichier déjà utilisé
aujourd'hui) — rien ne change côté résultats, exports ou format de ce
fichier.

### Cas limites

- **CSV absent au premier lancement d'un profil** : ne compte pas comme un
  blocage — le délai de grâce couvre ce cas, et l'absence de fichier est
  distinguée d'un fichier présent mais ancien.
- **`Stop-Process`/`Start-Process` échoue lui-même** : journalisé comme
  erreur explicite, pas de boucle silencieuse qui masquerait le problème.
- **Un superviseur du même profil tourne déjà** : un fichier verrou
  (`superviseur_<profil>.lock`, contenant le PID du superviseur) est écrit au
  démarrage et supprimé à la sortie (normale ou après abandon). Un nouveau
  lancement qui trouve un verrou pointant vers un PID PowerShell encore actif
  s'arrête immédiatement avec un message clair, plutôt que de superviser en
  double le même profil.

## Hors périmètre

- Notification active (toast Windows, email) — décidé explicitement contre.
- Dashboard/artifact de visualisation — décidé explicitement contre (et de
  toute façon incompatible : pas d'accès local depuis un artifact).
- Survie à un redémarrage machine / démarrage autonome via Task Scheduler —
  hors périmètre puisque le superviseur démarre avec le rattrapage lui-même.
- Couverture des runs quotidiens courts (`VeilleProspection`,
  `VeilleFluxNational`) — jamais concernés par ce blocage à ce jour.
- Résolution de la cause racine du blocage réseau (comportement Windows
  post-veille) — ce document ne fait qu'en absorber l'impact, comme
  `avec_delai_strict()` le fait déjà au niveau de l'appel HTTP individuel.
