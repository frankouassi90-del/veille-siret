Set-StrictMode -Version Latest
. "$PSScriptRoot\superviseur_logique.ps1"

Describe "Test-ProcessFige" {
    It "n'est pas fige si le CPU a bouge, meme si le CSV est ancien" {
        $maintenant = Get-Date
        $csvAncien = $maintenant.AddHours(-2)
        Test-ProcessFige -CpuDeltaSecondes 0.5 -DerniereEcritureCsv $csvAncien -Maintenant $maintenant | Should Be $false
    }

    It "n'est pas fige si le CPU est a zero mais le CSV est recent" {
        $maintenant = Get-Date
        $csvRecent = $maintenant.AddMinutes(-3)
        Test-ProcessFige -CpuDeltaSecondes 0 -DerniereEcritureCsv $csvRecent -Maintenant $maintenant | Should Be $false
    }

    It "est fige si le CPU est a zero et le CSV n'a pas bouge depuis exactement le seuil" {
        $maintenant = Get-Date
        $csvALaLimite = $maintenant.AddMinutes(-15)
        Test-ProcessFige -CpuDeltaSecondes 0 -DerniereEcritureCsv $csvALaLimite -Maintenant $maintenant -SeuilStalenessMinutes 15 | Should Be $true
    }

    It "est fige si le CPU est a zero et le CSV est tres ancien" {
        $maintenant = Get-Date
        $csvTresAncien = $maintenant.AddHours(-3)
        Test-ProcessFige -CpuDeltaSecondes 0 -DerniereEcritureCsv $csvTresAncien -Maintenant $maintenant | Should Be $true
    }

    It "n'est pas fige si le CSV n'a jamais ete ecrit (valeur nulle)" {
        $maintenant = Get-Date
        Test-ProcessFige -CpuDeltaSecondes 0 -DerniereEcritureCsv $null -Maintenant $maintenant | Should Be $false
    }
}

Describe "Test-DansDelaiDeGrace" {
    It "est dans le delai juste apres le demarrage" {
        $demarrage = Get-Date
        Test-DansDelaiDeGrace -DemarrageProcess $demarrage -Maintenant $demarrage.AddSeconds(1) | Should Be $true
    }

    It "est dans le delai juste avant l'echeance" {
        $demarrage = Get-Date
        Test-DansDelaiDeGrace -DemarrageProcess $demarrage -Maintenant $demarrage.AddMinutes(4).AddSeconds(59) -DelaiGraceMinutes 5 | Should Be $true
    }

    It "n'est plus dans le delai a exactement l'echeance" {
        $demarrage = Get-Date
        Test-DansDelaiDeGrace -DemarrageProcess $demarrage -Maintenant $demarrage.AddMinutes(5) -DelaiGraceMinutes 5 | Should Be $false
    }

    It "n'est plus dans le delai largement apres" {
        $demarrage = Get-Date
        Test-DansDelaiDeGrace -DemarrageProcess $demarrage -Maintenant $demarrage.AddMinutes(30) -DelaiGraceMinutes 5 | Should Be $false
    }
}

Describe "Get-NombreRelancesDansLaFenetre" {
    It "rend zero sans aucune relance" {
        Get-NombreRelancesDansLaFenetre -HorodatagesRelances @() -Maintenant (Get-Date) | Should Be 0
    }

    It "compte les relances toutes dans la fenetre" {
        $maintenant = Get-Date
        $relances = 1..5 | ForEach-Object { $maintenant.AddMinutes(-($_ * 10)) }
        Get-NombreRelancesDansLaFenetre -HorodatagesRelances $relances -Maintenant $maintenant -FenetreMinutes 60 | Should Be 5
    }

    It "exclut les relances hors fenetre" {
        $maintenant = Get-Date
        $relances = @($maintenant.AddMinutes(-10), $maintenant.AddMinutes(-30), $maintenant.AddHours(-2), $maintenant.AddHours(-3))
        Get-NombreRelancesDansLaFenetre -HorodatagesRelances $relances -Maintenant $maintenant -FenetreMinutes 60 | Should Be 2
    }

    It "inclut une relance a exactement la limite de la fenetre" {
        $maintenant = Get-Date
        $relances = @($maintenant.AddMinutes(-60))
        Get-NombreRelancesDansLaFenetre -HorodatagesRelances $relances -Maintenant $maintenant -FenetreMinutes 60 | Should Be 1
    }
}

Describe "Test-VerrouActif" {
    BeforeEach {
        $script:cheminTest = Join-Path $env:TEMP "superviseur_test_$([guid]::NewGuid()).lock"
    }
    AfterEach {
        Remove-Item -Path $script:cheminTest -ErrorAction SilentlyContinue
    }

    It "rend faux si le fichier verrou n'existe pas" {
        Test-VerrouActif -CheminVerrou $script:cheminTest | Should Be $false
    }

    It "rend vrai si le verrou pointe vers un PID vivant" {
        Set-Content -Path $script:cheminTest -Value "1234"
        Test-VerrouActif -CheminVerrou $script:cheminTest -EstProcessVivant { param($pid_a_verifier) $true } | Should Be $true
    }

    It "rend faux si le verrou pointe vers un PID mort" {
        Set-Content -Path $script:cheminTest -Value "1234"
        Test-VerrouActif -CheminVerrou $script:cheminTest -EstProcessVivant { param($pid_a_verifier) $false } | Should Be $false
    }

    It "rend faux si le contenu du verrou est illisible" {
        Set-Content -Path $script:cheminTest -Value "pas-un-pid"
        Test-VerrouActif -CheminVerrou $script:cheminTest -EstProcessVivant { param($pid_a_verifier) $true } | Should Be $false
    }
}

Describe "Set-Verrou et Remove-Verrou" {
    It "ecrit puis supprime le fichier verrou" {
        $chemin = Join-Path $env:TEMP "superviseur_test_$([guid]::NewGuid()).lock"
        Set-Verrou -CheminVerrou $chemin -ProcessId 4321
        Test-Path $chemin | Should Be $true
        (Get-Content $chemin -Raw).Trim() | Should Be "4321"
        Remove-Verrou -CheminVerrou $chemin
        Test-Path $chemin | Should Be $false
    }

    It "Remove-Verrou ne leve pas d'erreur si le fichier n'existe pas" {
        $chemin = Join-Path $env:TEMP "superviseur_test_$([guid]::NewGuid()).lock"
        { Remove-Verrou -CheminVerrou $chemin } | Should Not Throw
    }
}
