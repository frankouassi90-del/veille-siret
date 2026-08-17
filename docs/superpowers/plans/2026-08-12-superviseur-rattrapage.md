# Superviseur de rattrapage — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Détecter automatiquement qu'un run `--rattrapage-contacts` est figé (bug de socket post-veille Windows) et le relancer tout seul, avec une limite de relances et un journal persistant — sans intervention manuelle.

**Architecture:** Un script PowerShell d'orchestration (`superviser_rattrapage.ps1`) dot-source un fichier de fonctions pures et testables (`superviseur_logique.ps1` : détection de blocage, délai de grâce, fenêtre de relances, verrou anti-double-lancement). L'orchestration elle-même (lancement/surveillance/relance réels via `Start-Process`/`Stop-Process`/`Get-Process`) reste non testée unitairement — c'est de la glue OS, vérifiée manuellement en fin de plan, dans le même esprit que les `.cmd` déjà présents dans ce dépôt.

**Tech Stack:** PowerShell 5.1 (Windows 11, aucun droit admin disponible), Pester (module de test PowerShell fourni par défaut avec PowerShell 5.1 sur Windows 10/11 — version 3.4.0 typiquement).

## Global Constraints

- Chemin de l'interpréteur Python (fixe, ne jamais utiliser le `python` du PATH) : `C:\Users\frank\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe`
- Racine du projet : `C:\Users\frank\Desktop\veille-siret\`
- Aucun droit admin dans les sessions Claude Code (UAC deny-only constaté) — tout doit fonctionner en utilisateur standard.
- Fonctions PowerShell : verbes approuvés (`Test-`, `Get-`, `Set-`, `Remove-`) + noms français, cohérent avec le reste du projet (identifiants français, mots-clés du langage en anglais).
- Syntaxe Pester utilisée dans ce plan : forme moderne avec tiret (`Should -Be`, `Should -BeTrue`, `Should -BeFalse`). Si `Invoke-Pester` échoue avec une erreur de liaison de paramètre sur `-Be` (signe d'un Pester 3.x sans le module de compatibilité), retirer les tirets (`Should Be`, `Should Be $true`) — même sémantique, syntaxe historique. La Task 1 vérifie la version installée en premier.
- Encodage des CSV du projet : `utf-8-sig` avec BOM, délimiteur `;` — cohérent avec `Import-Csv -Delimiter ";" -Encoding UTF8`.

---

### Task 1: Fonctions de décision — détection de blocage

**Files:**
- Create: `superviseur_logique.ps1`
- Create: `superviseur_logique.Tests.ps1`

**Interfaces:**
- Produces: `Test-ProcessFige [-CpuDeltaSecondes <double>] [-DerniereEcritureCsv <DateTime?>] [-Maintenant <DateTime>] [-SeuilStalenessMinutes <int> = 15]` → `[bool]`

- [x] **Step 1: Vérifier la version de Pester disponible**

Run: `powershell -NoProfile -Command "Get-Module -ListAvailable Pester | Select-Object Name,Version"`
Note le résultat — sert de référence si la syntaxe `Should -Be` échoue plus tard (voir Global Constraints).

- [x] **Step 2: Écrire le fichier de test (échoue au départ — la fonction n'existe pas encore)**

Créer `superviseur_logique.Tests.ps1` :

```powershell
Set-StrictMode -Version Latest
. "$PSScriptRoot\superviseur_logique.ps1"

Describe "Test-ProcessFige" {
    It "n'est pas fige si le CPU a bouge, meme si le CSV est ancien" {
        $maintenant = Get-Date
        $csvAncien = $maintenant.AddHours(-2)
        Test-ProcessFige -CpuDeltaSecondes 0.5 -DerniereEcritureCsv $csvAncien -Maintenant $maintenant | Should -BeFalse
    }

    It "n'est pas fige si le CPU est a zero mais le CSV est recent" {
        $maintenant = Get-Date
        $csvRecent = $maintenant.AddMinutes(-3)
        Test-ProcessFige -CpuDeltaSecondes 0 -DerniereEcritureCsv $csvRecent -Maintenant $maintenant | Should -BeFalse
    }

    It "est fige si le CPU est a zero et le CSV n'a pas bouge depuis exactement le seuil" {
        $maintenant = Get-Date
        $csvALaLimite = $maintenant.AddMinutes(-15)
        Test-ProcessFige -CpuDeltaSecondes 0 -DerniereEcritureCsv $csvALaLimite -Maintenant $maintenant -SeuilStalenessMinutes 15 | Should -BeTrue
    }

    It "est fige si le CPU est a zero et le CSV est tres ancien" {
        $maintenant = Get-Date
        $csvTresAncien = $maintenant.AddHours(-3)
        Test-ProcessFige -CpuDeltaSecondes 0 -DerniereEcritureCsv $csvTresAncien -Maintenant $maintenant | Should -BeTrue
    }

    It "n'est pas fige si le CSV n'a jamais ete ecrit (valeur nulle)" {
        $maintenant = Get-Date
        Test-ProcessFige -CpuDeltaSecondes 0 -DerniereEcritureCsv $null -Maintenant $maintenant | Should -BeFalse
    }
}
```

- [x] **Step 3: Lancer les tests, vérifier qu'ils échouent**

Run: `powershell -NoProfile -Command "Invoke-Pester -Path .\superviseur_logique.Tests.ps1"`
Expected: échec — `Test-ProcessFige` n'est pas définie (le fichier `superviseur_logique.ps1` n'existe pas encore).

- [x] **Step 4: Créer `superviseur_logique.ps1` avec l'implémentation minimale**

```powershell
# -*- coding: utf-8 -*-
# Fonctions de decision pures du superviseur de rattrapage : aucun appel a
# Start-Process/Stop-Process/Get-Process ici, pour rester testables sans
# toucher de vrais processus. superviser_rattrapage.ps1 dot-source ce
# fichier et fait l'orchestration reelle.

function Test-ProcessFige {
    param(
        [double]$CpuDeltaSecondes,
        [Nullable[DateTime]]$DerniereEcritureCsv,
        [DateTime]$Maintenant,
        [int]$SeuilStalenessMinutes = 15
    )
    if ($CpuDeltaSecondes -gt 0) {
        return $false
    }
    if ($null -eq $DerniereEcritureCsv) {
        return $false
    }
    $ageMinutes = ($Maintenant - $DerniereEcritureCsv).TotalMinutes
    return $ageMinutes -ge $SeuilStalenessMinutes
}
```

- [x] **Step 5: Lancer les tests, vérifier qu'ils passent**

Run: `powershell -NoProfile -Command "Invoke-Pester -Path .\superviseur_logique.Tests.ps1"`
Expected: 5 tests, 0 échec.

- [x] **Step 6: Commit**

```bash
git add superviseur_logique.ps1 superviseur_logique.Tests.ps1
git commit -m "feat: ajoute Test-ProcessFige, detection de blocage par CPU+mtime"
```

---

### Task 2: Fonction de décision — délai de grâce

**Files:**
- Modify: `superviseur_logique.ps1`
- Modify: `superviseur_logique.Tests.ps1`

**Interfaces:**
- Produces: `Test-DansDelaiDeGrace [-DemarrageProcess <DateTime>] [-Maintenant <DateTime>] [-DelaiGraceMinutes <int> = 5]` → `[bool]`

- [x] **Step 1: Ajouter les tests (échouent — fonction pas encore définie)**

Ajouter à `superviseur_logique.Tests.ps1`, après le bloc `Describe "Test-ProcessFige"` :

```powershell
Describe "Test-DansDelaiDeGrace" {
    It "est dans le delai juste apres le demarrage" {
        $demarrage = Get-Date
        Test-DansDelaiDeGrace -DemarrageProcess $demarrage -Maintenant $demarrage.AddSeconds(1) | Should -BeTrue
    }

    It "est dans le delai juste avant l'echeance" {
        $demarrage = Get-Date
        Test-DansDelaiDeGrace -DemarrageProcess $demarrage -Maintenant $demarrage.AddMinutes(4).AddSeconds(59) -DelaiGraceMinutes 5 | Should -BeTrue
    }

    It "n'est plus dans le delai a exactement l'echeance" {
        $demarrage = Get-Date
        Test-DansDelaiDeGrace -DemarrageProcess $demarrage -Maintenant $demarrage.AddMinutes(5) -DelaiGraceMinutes 5 | Should -BeFalse
    }

    It "n'est plus dans le delai largement apres" {
        $demarrage = Get-Date
        Test-DansDelaiDeGrace -DemarrageProcess $demarrage -Maintenant $demarrage.AddMinutes(30) -DelaiGraceMinutes 5 | Should -BeFalse
    }
}
```

- [x] **Step 2: Lancer les tests, vérifier l'échec sur ce bloc**

Run: `powershell -NoProfile -Command "Invoke-Pester -Path .\superviseur_logique.Tests.ps1"`
Expected: les tests `Test-ProcessFige` passent toujours, les 4 nouveaux `Test-DansDelaiDeGrace` échouent (fonction non définie).

- [x] **Step 3: Ajouter l'implémentation à `superviseur_logique.ps1`**

Ajouter à la fin du fichier :

```powershell
function Test-DansDelaiDeGrace {
    param(
        [DateTime]$DemarrageProcess,
        [DateTime]$Maintenant,
        [int]$DelaiGraceMinutes = 5
    )
    return ($Maintenant - $DemarrageProcess).TotalMinutes -lt $DelaiGraceMinutes
}
```

- [x] **Step 4: Lancer les tests, vérifier qu'ils passent tous**

Run: `powershell -NoProfile -Command "Invoke-Pester -Path .\superviseur_logique.Tests.ps1"`
Expected: 9 tests, 0 échec.

- [x] **Step 5: Commit**

```bash
git add superviseur_logique.ps1 superviseur_logique.Tests.ps1
git commit -m "feat: ajoute Test-DansDelaiDeGrace, delai de grace apres lancement"
```

---

### Task 3: Fonction de décision — fenêtre de relances

**Files:**
- Modify: `superviseur_logique.ps1`
- Modify: `superviseur_logique.Tests.ps1`

**Interfaces:**
- Produces: `Get-NombreRelancesDansLaFenetre [-HorodatagesRelances <DateTime[]>] [-Maintenant <DateTime>] [-FenetreMinutes <int> = 60]` → `[int]`

- [x] **Step 1: Ajouter les tests (échouent)**

Ajouter à `superviseur_logique.Tests.ps1` :

```powershell
Describe "Get-NombreRelancesDansLaFenetre" {
    It "rend zero sans aucune relance" {
        Get-NombreRelancesDansLaFenetre -HorodatagesRelances @() -Maintenant (Get-Date) | Should -Be 0
    }

    It "compte les relances toutes dans la fenetre" {
        $maintenant = Get-Date
        $relances = 1..5 | ForEach-Object { $maintenant.AddMinutes(-($_ * 10)) }
        Get-NombreRelancesDansLaFenetre -HorodatagesRelances $relances -Maintenant $maintenant -FenetreMinutes 60 | Should -Be 5
    }

    It "exclut les relances hors fenetre" {
        $maintenant = Get-Date
        $relances = @($maintenant.AddMinutes(-10), $maintenant.AddMinutes(-30), $maintenant.AddHours(-2), $maintenant.AddHours(-3))
        Get-NombreRelancesDansLaFenetre -HorodatagesRelances $relances -Maintenant $maintenant -FenetreMinutes 60 | Should -Be 2
    }

    It "inclut une relance a exactement la limite de la fenetre" {
        $maintenant = Get-Date
        $relances = @($maintenant.AddMinutes(-60))
        Get-NombreRelancesDansLaFenetre -HorodatagesRelances $relances -Maintenant $maintenant -FenetreMinutes 60 | Should -Be 1
    }
}
```

- [x] **Step 2: Lancer les tests, vérifier l'échec sur ce bloc**

Run: `powershell -NoProfile -Command "Invoke-Pester -Path .\superviseur_logique.Tests.ps1"`
Expected: les 9 tests précédents passent, les 4 nouveaux échouent.

- [x] **Step 3: Ajouter l'implémentation**

Ajouter à la fin de `superviseur_logique.ps1` :

```powershell
function Get-NombreRelancesDansLaFenetre {
    param(
        [DateTime[]]$HorodatagesRelances = @(),
        [DateTime]$Maintenant,
        [int]$FenetreMinutes = 60
    )
    $seuil = $Maintenant.AddMinutes(-$FenetreMinutes)
    return @($HorodatagesRelances | Where-Object { $_ -ge $seuil }).Count
}
```

- [x] **Step 4: Lancer les tests, vérifier qu'ils passent tous**

Run: `powershell -NoProfile -Command "Invoke-Pester -Path .\superviseur_logique.Tests.ps1"`
Expected: 13 tests, 0 échec.

- [x] **Step 5: Commit**

```bash
git add superviseur_logique.ps1 superviseur_logique.Tests.ps1
git commit -m "feat: ajoute Get-NombreRelancesDansLaFenetre, comptage des relances recentes"
```

---

### Task 4: Verrou anti-double-lancement

**Files:**
- Modify: `superviseur_logique.ps1`
- Modify: `superviseur_logique.Tests.ps1`

**Interfaces:**
- Produces: `Test-VerrouActif [-CheminVerrou <string>] [-EstProcessVivant <scriptblock>]` → `[bool]`
- Produces: `Set-Verrou [-CheminVerrou <string>] [-ProcessId <int>]` → (aucun retour, écrit le fichier)
- Produces: `Remove-Verrou [-CheminVerrou <string>]` → (aucun retour, supprime le fichier si présent)
- Consumes (dans les tests) : `New-Item`, `Set-Content`, `Remove-Item` (cmdlets standard, fichiers temporaires sous `$env:TEMP`)

- [x] **Step 1: Ajouter les tests (échouent)**

Ajouter à `superviseur_logique.Tests.ps1` :

```powershell
Describe "Test-VerrouActif" {
    BeforeEach {
        $script:cheminTest = Join-Path $env:TEMP "superviseur_test_$([guid]::NewGuid()).lock"
    }
    AfterEach {
        Remove-Item -Path $script:cheminTest -ErrorAction SilentlyContinue
    }

    It "rend faux si le fichier verrou n'existe pas" {
        Test-VerrouActif -CheminVerrou $script:cheminTest | Should -BeFalse
    }

    It "rend vrai si le verrou pointe vers un PID vivant" {
        Set-Content -Path $script:cheminTest -Value "1234"
        Test-VerrouActif -CheminVerrou $script:cheminTest -EstProcessVivant { param($pid_a_verifier) $true } | Should -BeTrue
    }

    It "rend faux si le verrou pointe vers un PID mort" {
        Set-Content -Path $script:cheminTest -Value "1234"
        Test-VerrouActif -CheminVerrou $script:cheminTest -EstProcessVivant { param($pid_a_verifier) $false } | Should -BeFalse
    }

    It "rend faux si le contenu du verrou est illisible" {
        Set-Content -Path $script:cheminTest -Value "pas-un-pid"
        Test-VerrouActif -CheminVerrou $script:cheminTest -EstProcessVivant { param($pid_a_verifier) $true } | Should -BeFalse
    }
}

Describe "Set-Verrou et Remove-Verrou" {
    It "ecrit puis supprime le fichier verrou" {
        $chemin = Join-Path $env:TEMP "superviseur_test_$([guid]::NewGuid()).lock"
        Set-Verrou -CheminVerrou $chemin -ProcessId 4321
        Test-Path $chemin | Should -BeTrue
        (Get-Content $chemin -Raw).Trim() | Should -Be "4321"
        Remove-Verrou -CheminVerrou $chemin
        Test-Path $chemin | Should -BeFalse
    }

    It "Remove-Verrou ne leve pas d'erreur si le fichier n'existe pas" {
        $chemin = Join-Path $env:TEMP "superviseur_test_$([guid]::NewGuid()).lock"
        { Remove-Verrou -CheminVerrou $chemin } | Should -Not -Throw
    }
}
```

- [x] **Step 2: Lancer les tests, vérifier l'échec sur ces deux blocs**

Run: `powershell -NoProfile -Command "Invoke-Pester -Path .\superviseur_logique.Tests.ps1"`
Expected: les 13 tests précédents passent, les 6 nouveaux échouent.

- [x] **Step 3: Ajouter l'implémentation**

Ajouter à la fin de `superviseur_logique.ps1` :

```powershell
function Test-VerrouActif {
    param(
        [string]$CheminVerrou,
        [scriptblock]$EstProcessVivant = { param($pid_a_verifier) [bool](Get-Process -Id $pid_a_verifier -ErrorAction SilentlyContinue) }
    )
    if (-not (Test-Path $CheminVerrou)) {
        return $false
    }
    $contenu = (Get-Content -Path $CheminVerrou -Raw -ErrorAction SilentlyContinue)
    $pidVerrou = 0
    if (-not $contenu -or -not [int]::TryParse($contenu.Trim(), [ref]$pidVerrou)) {
        return $false
    }
    return (& $EstProcessVivant $pidVerrou)
}

function Set-Verrou {
    param(
        [string]$CheminVerrou,
        [int]$ProcessId
    )
    Set-Content -Path $CheminVerrou -Value $ProcessId -Encoding utf8
}

function Remove-Verrou {
    param([string]$CheminVerrou)
    Remove-Item -Path $CheminVerrou -ErrorAction SilentlyContinue
}
```

- [x] **Step 4: Lancer les tests, vérifier qu'ils passent tous**

Run: `powershell -NoProfile -Command "Invoke-Pester -Path .\superviseur_logique.Tests.ps1"`
Expected: 19 tests, 0 échec.

- [x] **Step 5: Commit**

```bash
git add superviseur_logique.ps1 superviseur_logique.Tests.ps1
git commit -m "feat: ajoute le verrou anti-double-lancement (Test/Set/Remove-Verrou)"
```

---

### Task 5: Script d'orchestration

**Files:**
- Create: `superviser_rattrapage.ps1`

**Interfaces:**
- Consumes: `Test-ProcessFige`, `Test-DansDelaiDeGrace`, `Get-NombreRelancesDansLaFenetre`, `Test-VerrouActif`, `Set-Verrou`, `Remove-Verrou` (toutes définies dans `superviseur_logique.ps1`, Tasks 1-4)
- Produces: exécutable en ligne de commande, `superviser_rattrapage.ps1 -Profil <string> [-Plafond <int> = 4000]`. Écrit `suivi_<Profil>.csv` (via le process Python supervisé), `rattrapage_<profil_underscore>_log.txt` (+ `.err`), `superviseur_<Profil>.log`, `superviseur_<Profil>.lock`.

Pas de tests unitaires pour cette tâche : c'est de l'orchestration OS directe
(`Start-Process`/`Stop-Process`/`Get-Process`), qui s'appuie sur les
fonctions déjà testées aux Tasks 1-4. Vérification manuelle en Task 8.

- [x] **Step 1: Écrire `superviser_rattrapage.ps1`**

```powershell
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Profil,
    [int]$Plafond = 4000
)

$ErrorActionPreference = "Stop"
. "$PSScriptRoot\superviseur_logique.ps1"

$PY = "C:\Users\frank\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe"
$Script = Join-Path $PSScriptRoot "veille_prospection.py"
$CsvPath = Join-Path $PSScriptRoot "suivi_$Profil.csv"
$LogRattrapage = Join-Path $PSScriptRoot "rattrapage_$($Profil -replace '-', '_')_log.txt"
$LogSuperviseur = Join-Path $PSScriptRoot "superviseur_$Profil.log"
$CheminVerrou = Join-Path $PSScriptRoot "superviseur_$Profil.lock"

$IntervalleVerifSecondes = 300
$IntervalleVerificationCourte = 60  # pendant le delai de grace, pour qu'une verification y tombe reellement
$FenetreCpuSecondes = 20
$DelaiGraceMinutes = 5
$SeuilStalenessMinutes = 15
$LimiteRelances = 5
$FenetreRelancesMinutes = 60

function Ecrire-Journal {
    param([string]$Message)
    $ligne = "{0:yyyy-MM-dd HH:mm:ss} - $Message" -f (Get-Date)
    Add-Content -Path $LogSuperviseur -Value $ligne
}

function Lancer-Rattrapage {
    # Redirection directe (pas de cmd.exe intermediaire) : le PID capture
    # est celui du vrai interprete Python, sans l'ambiguite parent/enfant
    # (shim venv vs interprete reel) observee dans la nuit du 2026-08-06 au
    # 2026-08-09. Consequence : stdout et stderr vont dans deux fichiers
    # separes (limitation de Start-Process, qui ne peut pas les fusionner
    # comme le `2>&1` du .cmd) — stdout reste dans le fichier habituel,
    # stderr dans un ".err" a cote (jamais sollicite pendant les blocages
    # observes, les pannes reseau etant toutes imprimees sur stdout).
    $arguments = @($Script, "--profil", $Profil, "--rattrapage-contacts", "--max-recherche-contact", $Plafond)
    try {
        return Start-Process -FilePath $PY -ArgumentList $arguments `
            -RedirectStandardOutput $LogRattrapage -RedirectStandardError "$LogRattrapage.err" `
            -WindowStyle Hidden -PassThru -ErrorAction Stop
    } catch {
        Ecrire-Journal "Echec du lancement du rattrapage : $_"
        throw
    }
}

function Arreter-Process {
    param([int]$ProcessId)
    try {
        Stop-Process -Id $ProcessId -Force -ErrorAction Stop
    } catch {
        Ecrire-Journal "Echec de l'arret du process ${ProcessId}: $_"
    }
}

function Lire-BilanCsv {
    $traitees = 0
    $avecTel = 0
    try {
        if (Test-Path $CsvPath) {
            $lignes = Import-Csv -Path $CsvPath -Delimiter ";" -Encoding UTF8
            $traitees = @($lignes | Where-Object { $_.derniere_recherche_contact }).Count
            $avecTel = @($lignes | Where-Object { $_.telephone }).Count
        }
    } catch {
        Ecrire-Journal "Impossible de lire le bilan depuis ${CsvPath}: $_"
    }
    return @{ Traitees = $traitees; AvecTel = $avecTel }
}

if (Test-VerrouActif -CheminVerrou $CheminVerrou) {
    Ecrire-Journal "Un superviseur pour le profil '$Profil' tourne deja (verrou actif) - arret."
    exit 1
}
Set-Verrou -CheminVerrou $CheminVerrou -ProcessId $PID

try {
    Ecrire-Journal "Demarrage du superviseur pour le profil '$Profil' (plafond $Plafond)."

    $process = Lancer-Rattrapage
    $demarrageProcess = Get-Date
    $horodatagesRelances = @()

    while ($true) {
        # Intervalle court pendant le delai de grace : avec un intervalle
        # egal au delai de grace, la toute premiere verification tombe
        # toujours juste APRES l'echeance (le sleep la depasse), et le
        # continue ci-dessous ne se declenche jamais - decouvert en review
        # de la Task 5. Un intervalle plus court garantit qu'au moins une
        # verification tombe reellement dans la fenetre de grace.
        $enDelaiDeGrace = Test-DansDelaiDeGrace -DemarrageProcess $demarrageProcess -Maintenant (Get-Date) -DelaiGraceMinutes $DelaiGraceMinutes
        $intervalleCourant = if ($enDelaiDeGrace) { $IntervalleVerificationCourte } else { $IntervalleVerifSecondes }
        Start-Sleep -Seconds $intervalleCourant

        $processActif = Get-Process -Id $process.Id -ErrorAction SilentlyContinue
        if (-not $processActif) {
            $bilan = Lire-BilanCsv
            Ecrire-Journal "Run termine (process arrete de lui-meme). Bilan : $($bilan.Traitees) traitees, $($bilan.AvecTel) avec telephone."
            break
        }

        $maintenant = Get-Date
        if (Test-DansDelaiDeGrace -DemarrageProcess $demarrageProcess -Maintenant $maintenant -DelaiGraceMinutes $DelaiGraceMinutes) {
            continue
        }

        $cpuAvant = $processActif.CPU
        Start-Sleep -Seconds $FenetreCpuSecondes
        $processApres = Get-Process -Id $process.Id -ErrorAction SilentlyContinue
        if (-not $processApres) {
            continue  # termine pendant la mesure - sera detecte au tour suivant
        }
        $delta = $processApres.CPU - $cpuAvant

        $derniereEcriture = $null
        if (Test-Path $CsvPath) {
            $derniereEcriture = (Get-Item $CsvPath).LastWriteTime
        }

        if (Test-ProcessFige -CpuDeltaSecondes $delta -DerniereEcritureCsv $derniereEcriture -Maintenant $maintenant -SeuilStalenessMinutes $SeuilStalenessMinutes) {
            $horodatagesRelances += $maintenant
            $nbRecentes = Get-NombreRelancesDansLaFenetre -HorodatagesRelances $horodatagesRelances -Maintenant $maintenant -FenetreMinutes $FenetreRelancesMinutes

            if ($nbRecentes -gt $LimiteRelances) {
                Ecrire-Journal "$LimiteRelances relances en moins d'1h - arret du superviseur, intervention manuelle necessaire."
                Arreter-Process -ProcessId $process.Id
                break
            }

            Ecrire-Journal "Blocage detecte (CPU immobile, CSV non modifie depuis $SeuilStalenessMinutes+ min) - relance (#$nbRecentes cette heure)."
            Arreter-Process -ProcessId $process.Id
            Start-Sleep -Seconds 2
            $process = Lancer-Rattrapage
            $demarrageProcess = Get-Date
        }
    }
} finally {
    Remove-Verrou -CheminVerrou $CheminVerrou
}
```

- [x] **Step 2: Vérification syntaxique**

Run: `powershell -NoProfile -Command "$null = [System.Management.Automation.PSParser]::Tokenize((Get-Content .\superviser_rattrapage.ps1 -Raw), [ref]$null); Write-Output 'Syntaxe OK'"`
Expected: `Syntaxe OK`, aucune erreur de parsing.

- [x] **Step 3: Commit**

```bash
git add superviser_rattrapage.ps1
git commit -m "feat: ajoute le script d'orchestration superviser_rattrapage.ps1"
```

---

### Task 6: Brancher le script existant sur le superviseur

**Files:**
- Modify: `rattrapage_resto_na.cmd`

- [x] **Step 1: Remplacer l'appel Python direct par l'appel au superviseur**

Contenu actuel (à remplacer) :

```bat
@echo off
REM Rattrapage contacts complet du profil resto-na (Nouvelle-Aquitaine, ~3900 fiches).
REM Tache ponctuelle (schtasks /sc once), independante de la session Claude qui l'a lancee.
REM Peut prendre plusieurs heures. Sortie journalisee dans rattrapage_resto_na_log.txt.
setlocal
set PY=C:\Users\frank\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe
set SCRIPT=%~dp0veille_prospection.py

"%PY%" "%SCRIPT%" --profil resto-na --rattrapage-contacts --max-recherche-contact 4000 > "%~dp0rattrapage_resto_na_log.txt" 2>&1
exit /b %ERRORLEVEL%
```

Nouveau contenu :

```bat
@echo off
REM Rattrapage contacts complet du profil resto-na (Nouvelle-Aquitaine, ~3900 fiches).
REM Delegue au superviseur PowerShell : detecte un blocage (bug de socket
REM post-veille Windows, voir docs\superpowers\specs\2026-08-12-superviseur-
REM rattrapage-design.md) et relance automatiquement, sans intervention
REM manuelle. Peut prendre plusieurs heures. Sortie du rattrapage journalisee
REM dans rattrapage_resto_na_log.txt, evenements du superviseur dans
REM superviseur_resto-na.log (accumule, jamais tronque).
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0superviser_rattrapage.ps1" -Profil resto-na -Plafond 4000
exit /b %ERRORLEVEL%
```

- [x] **Step 2: Commit**

```bash
git add rattrapage_resto_na.cmd
git commit -m "feat: rattrapage_resto_na.cmd delegue au superviseur automatique"
```

---

### Task 7: Étendre le `.gitignore`

**Files:**
- Modify: `.gitignore`

- [x] **Step 1: Remplacer la ligne unique par des motifs génériques, ajouter les fichiers du superviseur**

Contenu actuel (à remplacer) :

```
# Données personnelles (prospects) et fichiers d'état générés
exports/
suivi*.csv
etat*.json
rattrapage*.json
rattrapage_resto_na_log.txt
```

Nouveau contenu :

```
# Données personnelles (prospects) et fichiers d'état générés
exports/
suivi*.csv
etat*.json
rattrapage*.json
rattrapage_*_log.txt
rattrapage_*_log.txt.err

# Superviseur de rattrapage : journal accumule + verrou transitoire
superviseur_*.log
superviseur_*.lock
```

(`rattrapage_resto_na_log.txt` était nommé en dur pour ce seul profil — le
motif générique couvre aussi un futur `rattrapage_national_log.txt` etc.)

- [x] **Step 2: Vérifier que git ne suit aucun des fichiers concernés**

Run: `git status --porcelain`
Expected: aucun fichier `rattrapage_*_log.txt*`, `superviseur_*.log` ou `superviseur_*.lock` listé comme suivi.

- [x] **Step 3: Commit**

```bash
git add .gitignore
git commit -m "chore: generalise le gitignore des logs de rattrapage, ajoute ceux du superviseur"
```

---

### Task 8: Vérification manuelle de bout en bout

Pas de code à écrire — cette tâche valide le comportement réel du
superviseur, ce que les tests unitaires (glue OS non testée, Task 5) ne
couvrent pas.

**Contexte** : le backlog `resto-na` est déjà à 100% (3914/3914, terminé le
2026-08-10) — pas de vrai stock à traiter pour ce profil. Le profil
`national` a un backlog réel en cours (`suivi_national.csv`, alimenté
quotidiennement par la tâche planifiée `VeilleProspection`) : un petit
plafond dessus constitue un test réaliste et sans risque (le même traitement
qu'il subit déjà chaque matin, juste déclenché manuellement sur quelques
fiches).

Un blocage réel (bug de socket post-veille) n'est pas reproductible à la
demande — cette vérification couvre tout ce qui peut l'être
déterministement ; la détection de blocage elle-même est déjà couverte par
les 19 tests Pester des Tasks 1-4.

- [x] **Step 1 : Run propre de bout en bout, petit plafond**

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\superviser_rattrapage.ps1 -Profil national -Plafond 5
```

Vérifier pendant l'exécution :
- `superviseur_national.lock` apparaît, contient un PID qui correspond à un
  process `powershell.exe` actif (`Get-Process -Id (Get-Content
  .\superviseur_national.lock)`).
- `superviseur_national.log` contient la ligne de démarrage.
- `rattrapage_national_log.txt` se remplit (même contenu qu'un rattrapage
  normal).

Après la fin (5 fiches traitées, run court) :
- Le process s'est arrêté de lui-même, le superviseur aussi (pas de boucle
  infinie sur un run fini).
- `superviseur_national.log` contient la ligne de bilan final avec des
  chiffres cohérents avec `suivi_national.csv`.
- `superviseur_national.lock` a été supprimé.

- [x] **Step 2 : Vérifier la détection "process disparu"**

Relancer avec un plafond très bas pour avoir le temps d'intervenir :

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\superviser_rattrapage.ps1 -Profil national -Plafond 2
```

Une fois le process Python démarré (vérifier via `Get-Process python`), le
tuer manuellement (`Stop-Process -Id <pid> -Force`) avant la fin naturelle
du run. Vérifier qu'au prochain cycle de vérification, le superviseur
détecte l'absence du process et s'arrête proprement (bilan + suppression du
verrou), sans tenter de le relancer (comportement attendu : un arrêt propre
n'est pas un blocage).

- [x] **Step 3 : Vérifier le verrou anti-double-lancement**

Lancer un superviseur sur `national`, puis, pendant qu'il tourne, en lancer
un second sur le même profil dans une autre fenêtre PowerShell :

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\superviser_rattrapage.ps1 -Profil national -Plafond 5
```

Vérifier que le second s'arrête immédiatement (`exit 1`) avec le message de
verrou actif dans `superviseur_national.log`, sans lancer de second process
Python.

- [x] **Step 4 : Nettoyage**

Une fois les vérifications faites, supprimer les fichiers de test générés
si besoin (`superviseur_national.log`, `rattrapage_national_log.txt*`) —
ils sont dans `.gitignore` donc sans risque pour le dépôt, mais autant
repartir propre pour le prochain vrai rattrapage.

- [x] **Step 5 : Commit final si des ajustements ont été nécessaires**

Si la vérification manuelle a révélé un bug (comportement différent de ce
qui est décrit ci-dessus), corriger le fichier concerné et committer avec un
message décrivant le correctif, puis relancer les Steps 1-3 concernés avant
de considérer la tâche terminée.
