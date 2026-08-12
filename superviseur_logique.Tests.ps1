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
