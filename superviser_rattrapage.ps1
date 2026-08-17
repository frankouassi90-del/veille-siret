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
# 45 min (et non 15) : le CSV n'est sauvegarde que tous les 50 fiches, et une
# seule fiche peut legitimement bloquer ~75s dans un contexte reseau degrade
# (4 miroirs Overpass a 15s de delai dur chacun, puis HERE). 50 fiches dans
# ce contexte peuvent donc depasser 15 min sans ecriture CSV alors que le
# process est parfaitement sain - un seuil trop serre declencherait un
# kill+relance a tort, gaspillant le budget de relances (voir LimiteRelances)
# et tronquant le log de la tentative en cours (voir Lancer-Rattrapage).
$SeuilStalenessMinutes = 45
$LimiteRelances = 5
$FenetreRelancesMinutes = 60

function Ecrire-Journal {
    param([string]$Message)
    $ligne = "{0:yyyy-MM-dd HH:mm:ss} - $Message" -f (Get-Date)
    Add-Content -Path $LogSuperviseur -Value $ligne
}

function Archiver-LogSiPresent {
    # Renomme un log existant en lui inserant un horodatage avant son
    # extension (ex. rattrapage_resto_na_log.txt -> ..._log.20260812-143022.txt)
    # au lieu de le laisser ecraser par la prochaine redirection Start-Process.
    # Sans ca, chaque relance efface la trace de ce qui s'est passe juste
    # avant le blocage detecte - precisement ce qu'il faut pour comprendre
    # pourquoi ca a bloque.
    param(
        [string]$Chemin,
        [string]$Horodatage
    )
    if (-not (Test-Path $Chemin)) {
        return
    }
    $dossier = Split-Path -Parent $Chemin
    $nomBase = [System.IO.Path]::GetFileNameWithoutExtension($Chemin)
    $extension = [System.IO.Path]::GetExtension($Chemin)
    $cheminArchive = Join-Path $dossier "$nomBase.$Horodatage$extension"
    Move-Item -Path $Chemin -Destination $cheminArchive -Force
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
    $horodatage = Get-Date -Format "yyyyMMdd-HHmmss"
    Archiver-LogSiPresent -Chemin $LogRattrapage -Horodatage $horodatage
    Archiver-LogSiPresent -Chemin "$LogRattrapage.err" -Horodatage $horodatage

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

    $bilanReference = Lire-BilanCsv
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
            # Bilan relatif a CETTE session (depuis le dernier (re)lancement),
            # pas le total cumule du CSV depuis toujours - sinon un run qui ne
            # trouve aucune fiche eligible (backlog deja termine, ou plantage
            # immediat) loguerait le total historique comme si c'etait un
            # succes de cette nuit.
            $bilanActuel = Lire-BilanCsv
            # Plancher a 0 : si Lire-BilanCsv retombe sur son repli {0;0} pour
            # une seule des deux lectures (Import-Csv en echec cote reference
            # ou cote final), le delta ne doit pas s'afficher negatif dans le
            # journal.
            $deltaTraitees = [Math]::Max(0, $bilanActuel.Traitees - $bilanReference.Traitees)
            $deltaAvecTel = [Math]::Max(0, $bilanActuel.AvecTel - $bilanReference.AvecTel)
            $resumeSession = "Cette session : +$deltaTraitees traitees, +$deltaAvecTel avec telephone (total cumule : $($bilanActuel.Traitees) traitees, $($bilanActuel.AvecTel) avec telephone)."

            # Code de sortie lu sur l'objet retourne par Start-Process (pas
            # $processActif, qui est $null ici) : distingue un arret normal
            # d'un plantage, pour ne pas confondre les deux dans le journal.
            $codeSortie = $null
            if ($process.HasExited) {
                $codeSortie = $process.ExitCode
            }

            if ($null -ne $codeSortie -and $codeSortie -ne 0) {
                Ecrire-Journal "Run termine avec code de sortie $codeSortie (probable erreur) - verifier $LogRattrapage. $resumeSession"
            } else {
                Ecrire-Journal "Run termine. $resumeSession"
            }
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
            # Bilan de reference remis a jour ici : le CSV a pu progresser
            # entre le debut de session precedent et cette relance (sauvegarde
            # periodique tous les 50 fiches avant le blocage).
            $bilanReference = Lire-BilanCsv
            $process = Lancer-Rattrapage
            $demarrageProcess = Get-Date
        }
    }
} catch {
    # Erreur inattendue (ex. Add-Content en echec, race sur Get-Item $CsvPath) :
    # sans ce catch, le superviseur mourrait en silence en laissant le process
    # Python surveille orphelin (toujours vivant, mais plus supervise par
    # personne). On tue d'abord le process surveille s'il existe encore, on
    # journalise ensuite, puis on relance l'erreur pour que le superviseur se
    # termine avec un code d'erreur visible plutot que de disparaitre sans
    # trace. Ordre important : si l'erreur qui a declenche ce catch est un
    # echec d'Add-Content (le scenario cite juste au-dessus), Ecrire-Journal
    # echoue a son tour ($ErrorActionPreference = "Stop") - si elle passait
    # en premier, elle interromprait le catch avant Arreter-Process et le
    # process surveille resterait orphelin, exactement le bug que ce catch
    # est cense corriger.
    if ($process) {
        Arreter-Process -ProcessId $process.Id
    }
    Ecrire-Journal "Erreur inattendue dans la boucle de supervision : $_"
    throw
} finally {
    Remove-Verrou -CheminVerrou $CheminVerrou
}
