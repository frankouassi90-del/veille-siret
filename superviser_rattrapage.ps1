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
$IntervalleVerificationCourte = 60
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
        # Determiner l'intervalle de veille selon le delai de grace :
        # tant qu'on est dans le delai, vérifier plus souvent pour que
        # Test-DansDelaiDeGrace puisse effectivement protéger la phase initiale.
        $maintenant = Get-Date
        $enDelaiDeGrace = Test-DansDelaiDeGrace -DemarrageProcess $demarrageProcess -Maintenant $maintenant -DelaiGraceMinutes $DelaiGraceMinutes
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
