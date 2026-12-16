# Entfernt die Fotowand von diesem Windows-Laptop (Regie, Station oder Beamer).
#
#   Doppelklick auf deinstallieren.bat      alles entfernen (fragt vorher nach)
#   deinstallieren.bat -Probe               nur anzeigen, nichts ändern
#   deinstallieren.bat -Ordner "D:\Foto"    wenn das Programm nicht in C:\Fotowand liegt
#
# Auch uv wird entfernt, samt seinen Python-Versionen und Einstellungen (gedacht für Leihlaptops).
# Fotos werden nicht gelöscht, sondern neben den Programmordner verschoben.
# Unter dem Windows-Benutzer ausführen, der die Fotowand benutzt hat, nicht "als Administrator".
param(
    [string]$Ordner = "",
    [switch]$Probe
)

$probleme = New-Object System.Collections.Generic.List[string]

function Schritt($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Gut($text) { Write-Host "   $text" -ForegroundColor Green }
function Info($text) { Write-Host "   $text" }
function Problem($text) { Write-Host "   $text" -ForegroundColor Yellow; $probleme.Add($text) }
function Ende { Write-Host ""; [void](Read-Host "Eingabetaste zum Schließen"); exit }

function Ist-Fotowand([string]$pfad) {
    if (-not $pfad) { return $false }
    $projekt = Join-Path $pfad "pyproject.toml"
    if (-not (Test-Path -LiteralPath $projekt -PathType Leaf)) { return $false }
    if (-not (Test-Path -LiteralPath (Join-Path $pfad "fotowand\cli.py") -PathType Leaf)) { return $false }
    return [bool](Select-String -LiteralPath $projekt -Pattern '^\s*name\s*=\s*"fotowand"' -Quiet)
}

function Loesche-Ordner([string]$pfad) {
    # Verknüpfte Ordner werden dabei nicht verfolgt, nur die Verknüpfung selbst verschwindet
    foreach ($versuch in 1..5) {
        try {
            Get-ChildItem -LiteralPath $pfad -Recurse -Force -File -ErrorAction SilentlyContinue |
                Where-Object { $_.IsReadOnly } | ForEach-Object { $_.IsReadOnly = $false }
            [IO.Directory]::Delete($pfad, $true)
            return $true
        } catch {
            $script:grund = $_.Exception.GetBaseException().Message
            Start-Sleep -Seconds 2
        }
    }
    return -not (Test-Path -LiteralPath $pfad)
}

# --- Programmordner finden ---------------------------------------------------------------------

if ($Ordner) {
    if (-not (Ist-Fotowand $Ordner)) {
        Write-Host "In '$Ordner' liegt keine Fotowand. Es wurde nichts geändert." -ForegroundColor Yellow
        Ende
    }
} elseif (Ist-Fotowand $PSScriptRoot) {
    $Ordner = $PSScriptRoot
} elseif (Ist-Fotowand "C:\Fotowand") {
    $Ordner = "C:\Fotowand"
}

if ($Ordner) {
    $Ordner = (Get-Item -LiteralPath $Ordner -Force).FullName.TrimEnd("\")
    $eintrag = Get-Item -LiteralPath $Ordner -Force
    if (-not $eintrag.Parent -or ($eintrag.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        Write-Host "'$Ordner' ist ein Laufwerk oder eine Verknüpfung. Es wurde nichts geändert." -ForegroundColor Yellow
        Ende
    }

    # Aus dem eigenen Ordner heraus kann sich das Skript nicht löschen: aus TEMP neu starten
    if ("$PSScriptRoot\".StartsWith("$Ordner\", [StringComparison]::OrdinalIgnoreCase)) {
        $kopie = Join-Path $env:TEMP "fotowand-deinstallieren.ps1"
        try {
            Copy-Item -LiteralPath $PSCommandPath -Destination $kopie -Force -ErrorAction Stop
            $argumente = "-NoProfile -ExecutionPolicy Bypass -File `"$kopie`" -Ordner `"$Ordner`""
            if ($Probe) { $argumente += " -Probe" }
            Start-Process powershell.exe -ArgumentList $argumente -WorkingDirectory $env:TEMP -ErrorAction Stop
        } catch {
            Write-Host "Neustart aus TEMP ging nicht: $($_.Exception.Message)" -ForegroundColor Yellow
            Ende
        }
        exit
    }
}
Set-Location $env:TEMP

# --- Bestandsaufnahme (nur lesen) --------------------------------------------------------------

Write-Host "Fotowand entfernen" -ForegroundColor Cyan
Write-Host "Suche läuft, das kann eine Minute dauern ..."

$prozesse = @()
$fotoordner = @()
if ($Ordner) {
    $prozesse = @(Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $PID -and
        $_.Name -match '^(python\w*|uv|uvw|fotowand|cmd|msedge)\.exe$' -and
        "$($_.CommandLine)" -notmatch 'deinstallieren' -and
        (
            "$($_.CommandLine)".IndexOf("$Ordner\", [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            "$($_.ExecutablePath)".StartsWith("$Ordner\", [StringComparison]::OrdinalIgnoreCase) -or
            ($_.Name -eq 'uv.exe' -and "$($_.CommandLine)" -match '\sfotowand\s+(start|station)\b')
        )
    })

    # data, data-station, umbenannte Ordner früherer Veranstaltungen und der Ordner aus config.toml
    $fotoordner = @(Get-ChildItem -LiteralPath $Ordner -Directory -Force |
        Where-Object { $_.Name -match '^(data|data-.*|testfotos)$' } | ForEach-Object { $_.FullName })
    $config = Join-Path $Ordner "config.toml"
    if (Test-Path -LiteralPath $config) {
        $zeile = Get-Content -LiteralPath $config -Encoding UTF8 |
            Where-Object { $_ -match '^\s*daten\s*=' } | Select-Object -First 1
        if ($zeile -match '^\s*daten\s*=\s*["''](.+?)["'']') {
            $eigener = [IO.Path]::GetFullPath([IO.Path]::Combine($Ordner, $Matches[1].Replace("\\", "\"))).TrimEnd("\")
            if ((Test-Path -LiteralPath $eigener -PathType Container) -and $fotoordner -notcontains $eigener) {
                if ($eigener.StartsWith("$Ordner\", [StringComparison]::OrdinalIgnoreCase)) {
                    $fotoordner += $eigener
                } else {
                    Info "Der Fotoordner '$eigener' liegt außerhalb und bleibt unverändert."
                }
            }
        }
    }
}

# So benennt die Fotowand ihr Stammzertifikat: "Fotowand" und sechs Zeichen
$zertifikate = @(Get-ChildItem Cert:\CurrentUser\Root |
    Where-Object { $_.Subject -cmatch '^CN=Fotowand [0-9a-f]{6}$' -and $_.Issuer -eq $_.Subject })

# Verknüpfungen auf Desktop und im Autostart: Beamer-Anzeige oder Ziel im Programmordner
$verknuepfungen = @()
$shell = New-Object -ComObject WScript.Shell
foreach ($ort in @([Environment]::GetFolderPath("Startup"), [Environment]::GetFolderPath("Desktop"))) {
    if (-not $ort) { continue }
    foreach ($datei in @(Get-ChildItem -LiteralPath $ort -Filter *.lnk -File -ErrorAction SilentlyContinue)) {
        $lnk = $shell.CreateShortcut($datei.FullName)
        $anzeige = $lnk.TargetPath -match '\\msedge\.exe$' -and $lnk.Arguments -match '--kiosk' -and
            $lnk.Arguments -match ':\d+/(display|karte|regie)\b'
        $programm = $Ordner -and "$($lnk.TargetPath)\".StartsWith("$Ordner\", [StringComparison]::OrdinalIgnoreCase)
        if ($anzeige -or $programm) { $verknuepfungen += $datei.FullName }
    }
}

# Die Freigabe gilt für das Python, das uv für die Fotowand geholt hat (3.12)
$uvPython = "^" + [regex]::Escape("$env:APPDATA\uv\python\") + 'cpython-3\.12[^\\]*\\pythonw?\.exe$'
$regeln = @()
try {
    $regeln = @(Get-NetFirewallApplicationFilter -ErrorAction Stop | Where-Object {
        $programm = [Environment]::ExpandEnvironmentVariables("$($_.Program)")
        $programm -match $uvPython -or
            ($Ordner -and $programm.StartsWith("$Ordner\", [StringComparison]::OrdinalIgnoreCase))
    } | ForEach-Object { $_.InstanceID } | Select-Object -Unique)
} catch {
    Problem "Firewall-Regeln konnten nicht gelesen werden: $($_.Exception.Message)"
}

$uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
$uvOrdner = @("$env:LOCALAPPDATA\uv", "$env:APPDATA\uv" | Where-Object { Test-Path -LiteralPath $_ })
$uvDa = (Test-Path -LiteralPath $uv) -or $uvOrdner.Count -gt 0

# --- Zeigen und einmal fragen ------------------------------------------------------------------

Schritt "Gefunden"
if ($Ordner) { Info "Programmordner:   $Ordner  (wird gelöscht)" } else { Info "Programmordner:   keiner" }
foreach ($pfad in $fotoordner) { Info "Fotos und Daten:  $pfad  (wird verschoben, nicht gelöscht)" }
if ($prozesse.Count) { Info "Die Fotowand läuft noch und wird beendet. Steckt eine Karte, erst fertig kopieren lassen." }
foreach ($z in $zertifikate) { Info "Zertifikat:       $($z.Subject)" }
foreach ($v in $verknuepfungen) { Info "Verknüpfung:      $v" }
Info "Firewall-Regeln:  $($regeln.Count)"
if ($uvDa) { Info "uv:               wird mit allen seinen Python-Versionen entfernt" }

if ($Probe) {
    Write-Host ""
    Write-Host "Nur Probe: Es wurde nichts geändert." -ForegroundColor Green
    Ende
}
if (-not ($Ordner -or $zertifikate.Count -or $verknuepfungen.Count -or $regeln.Count -or $uvDa)) {
    Write-Host ""
    Write-Host "Hier ist nichts zu entfernen." -ForegroundColor Green
    Ende
}

Write-Host ""
if ((Read-Host "Jetzt entfernen? Das lässt sich nicht rückgängig machen. (J/N)") -notmatch '^\s*(j|ja)\s*$') {
    Write-Host "Abgebrochen, nichts geändert."
    Ende
}

# --- Entfernen ---------------------------------------------------------------------------------

if ($prozesse.Count) {
    Schritt "Fotowand beenden"
    foreach ($p in $prozesse) { & taskkill.exe /T /F /PID $p.ProcessId 2>$null | Out-Null }
    Start-Sleep -Seconds 2
    Gut "Beendet."
}

$fotosSicher = $true
$sicherung = ""
if ($fotoordner.Count) {
    Schritt "Fotos in Sicherheit bringen"
    # Neben dem Programmordner, also auf demselben Laufwerk: verschieben statt kopieren
    $sicherung = "$Ordner-Fotos-$(Get-Date -Format 'yyyy-MM-dd-HHmmss')"
    try {
        New-Item -ItemType Directory -Path $sicherung -ErrorAction Stop | Out-Null
        foreach ($pfad in $fotoordner) {
            [IO.Directory]::Move($pfad, (Join-Path $sicherung (Split-Path $pfad -Leaf)))
        }
        Gut "Liegen jetzt in $sicherung"
    } catch {
        $fotosSicher = $false
        Problem "Fotos konnten nicht verschoben werden: $($_.Exception.GetBaseException().Message)"
    }
}

if ($zertifikate.Count) {
    Schritt "Zertifikat entfernen (Windows fragt nach: Ja)"
    foreach ($z in $zertifikate) {
        try { Remove-Item -LiteralPath "Cert:\CurrentUser\Root\$($z.Thumbprint)" -ErrorAction Stop } catch { }
        if (Test-Path -LiteralPath "Cert:\CurrentUser\Root\$($z.Thumbprint)") {
            Problem "Zertifikat '$($z.Subject)' ist noch da. Skript noch einmal starten und mit Ja bestätigen."
        } else {
            Gut "$($z.Subject) entfernt."
        }
    }
}

if ($verknuepfungen.Count) {
    Schritt "Verknüpfungen entfernen"
    foreach ($v in $verknuepfungen) {
        try { Remove-Item -LiteralPath $v -Force -ErrorAction Stop; Gut "$v entfernt." }
        catch { Problem "$v konnte nicht gelöscht werden: $($_.Exception.Message)" }
    }
}

if ($regeln.Count) {
    Schritt "Firewall-Regeln entfernen (Windows fragt nach Administratorrechten)"
    # Nur dieser Schritt läuft als Administrator
    $namen = ($regeln | ForEach-Object { "'" + $_.Replace("'", "''") + "'" }) -join ","
    $befehl = "try { Remove-NetFirewallRule -Name $namen -ErrorAction Stop; exit 0 } catch { exit 1 }"
    $kodiert = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($befehl))
    try {
        $admin = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -WindowStyle Hidden `
            -ArgumentList "-NoProfile -EncodedCommand $kodiert" -ErrorAction Stop
        if ($admin.ExitCode -eq 0) { Gut "$($regeln.Count) entfernt." }
        else { Problem "Firewall-Regeln konnten nicht entfernt werden." }
    } catch {
        Problem "Firewall-Regeln sind noch da (Administratorrechte abgelehnt)."
    }
}

if ($Ordner) {
    Schritt "Programmordner löschen"
    if (-not $fotosSicher) {
        Problem "$Ordner wurde NICHT gelöscht, weil dort noch Fotos liegen."
    } elseif (Loesche-Ordner $Ordner) {
        Gut "$Ordner gelöscht."
    } else {
        Problem "$Ordner ließ sich nicht ganz löschen ($grund). Laptop neu starten und den Rest von Hand löschen."
    }
}

if ($uvDa) {
    Schritt "uv entfernen"
    if (Test-Path -LiteralPath $uv) {
        # Entfernt auch die Einträge, mit denen uv sein Python bei Windows angemeldet hat
        & $uv python uninstall --all
        & $uv cache clean
    }
    foreach ($name in "uv.exe", "uvx.exe", "uvw.exe") {
        $datei = Join-Path (Split-Path $uv) $name
        if (Test-Path -LiteralPath $datei) {
            try { Remove-Item -LiteralPath $datei -Force -ErrorAction Stop }
            catch { Problem "$datei konnte nicht gelöscht werden: $($_.Exception.Message)" }
        }
    }
    foreach ($pfad in $uvOrdner) {
        if ((Test-Path -LiteralPath $pfad) -and -not (Loesche-Ordner $pfad)) {
            Problem "$pfad ließ sich nicht ganz löschen ($grund)."
        }
    }
    if (-not (Test-Path -LiteralPath $uv)) { Gut "uv entfernt." }
}
$anderes = Get-Command uv.exe -ErrorAction SilentlyContinue
if ($anderes) { Problem "uv liegt noch in $($anderes.Source). Über Einstellungen > Apps entfernen." }

# --- Ergebnis ----------------------------------------------------------------------------------

Schritt "Ergebnis"
if ($probleme.Count) {
    Write-Host "   Nicht alles hat geklappt:" -ForegroundColor Yellow
    foreach ($p in $probleme) { Write-Host "   - $p" -ForegroundColor Yellow }
} else {
    Gut "Die Fotowand ist entfernt."
}
if ($sicherung -and (Test-Path -LiteralPath $sicherung)) {
    Write-Host ""
    Write-Host "   ACHTUNG: Die Fotos liegen noch auf diesem Laptop: $sicherung" -ForegroundColor Yellow
    Write-Host "   Vor der Rückgabe sichern, dann den Ordner löschen und den Papierkorb leeren." -ForegroundColor Yellow
    Write-Host ""
}
Info "Von Hand zurückstellen, falls geändert: automatische Wiedergabe, Energieoptionen, Windows Update."
Ende
