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

function Test-DansDelaiDeGrace {
    param(
        [DateTime]$DemarrageProcess,
        [DateTime]$Maintenant,
        [int]$DelaiGraceMinutes = 5
    )
    return ($Maintenant - $DemarrageProcess).TotalMinutes -lt $DelaiGraceMinutes
}

function Get-NombreRelancesDansLaFenetre {
    param(
        [DateTime[]]$HorodatagesRelances = @(),
        [DateTime]$Maintenant,
        [int]$FenetreMinutes = 60
    )
    $seuil = $Maintenant.AddMinutes(-$FenetreMinutes)
    return @($HorodatagesRelances | Where-Object { $_ -ge $seuil }).Count
}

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
