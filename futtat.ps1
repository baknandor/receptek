#Requires -Version 5.1
<#
  Receptgyujto - egyparancsos futtatas Windowson.

  Hasznalat: nyisd meg ezt a mappat PowerShellben, es ird be:

      .\futtat.ps1

  Ha a PowerShell nem engedi lefuttatni, ezzel indul:

      powershell -ExecutionPolicy Bypass -File .\futtat.ps1

  Kapcsolok:
      -NincsKep        ne toltse le a fotokat
      -NincsBongeszo   ne hasznaljon Playwright bongeszot (gyorsabb, de kevesebb oldal jon at)
      -CsakGyujtes     csak gyujtsön, ne irja vissza az index.html-be
#>
param(
    [switch]$NincsKep,
    [switch]$NincsBongeszo,
    [switch]$CsakGyujtes
)

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

# Az ékezetek helyes megjelenéséhez
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $env:PYTHONIOENCODING = 'utf-8'
} catch { }

Write-Host ""
Write-Host "=== Receptgyűjtő ===" -ForegroundColor Cyan
Write-Host ""

if (-not (Test-Path 'index.html') -or -not (Test-Path 'gyujto\receptgyujto.py')) {
    Write-Host "Ezt a scriptet a receptek repó mappájából kell futtatni" -ForegroundColor Red
    Write-Host "(ott, ahol az index.html és a gyujto mappa van)." -ForegroundColor Red
    exit 1
}

# --- Python megkeresése (a Microsoft Store álparancsát kihagyjuk) ---
$pythonExe = $null
$pythonArgs = @()
foreach ($jelolt in @(@('py', '-3'), @('python'))) {
    $exe = $jelolt[0]
    $argumentumok = @()
    if ($jelolt.Count -gt 1) { $argumentumok = $jelolt[1..($jelolt.Count - 1)] }
    $parancs = Get-Command $exe -ErrorAction SilentlyContinue
    if (-not $parancs) { continue }
    try {
        $verzio = & $exe @argumentumok --version 2>&1
        if ($LASTEXITCODE -eq 0 -and "$verzio" -match 'Python 3') {
            $pythonExe = $exe
            $pythonArgs = $argumentumok
            Write-Host "Python megvan: $verzio" -ForegroundColor Green
            break
        }
    } catch { }
}

if (-not $pythonExe) {
    Write-Host "Nem találok Python 3-at a gépen." -ForegroundColor Red
    Write-Host "Telepítsd innen: https://www.python.org/downloads/windows/" -ForegroundColor Yellow
    Write-Host "A telepítőben pipáld be az 'Add python.exe to PATH' jelölőnégyzetet," -ForegroundColor Yellow
    Write-Host "majd nyiss egy ÚJ PowerShell ablakot, és futtasd újra ezt a scriptet." -ForegroundColor Yellow
    exit 1
}

# --- Külön Python-környezet a mappában, hogy ne írjunk a rendszerbe ---
$venv = Join-Path $PSScriptRoot '.venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $venvPython)) {
    Write-Host "Python-környezet létrehozása (.venv)..." -ForegroundColor Cyan
    & $pythonExe @pythonArgs -m venv $venv
    if (-not (Test-Path $venvPython)) {
        Write-Host "A .venv létrehozása nem sikerült." -ForegroundColor Red
        exit 1
    }
}

Write-Host "Függőségek telepítése..." -ForegroundColor Cyan
& $venvPython -m pip install --upgrade pip --quiet --disable-pip-version-check
& $venvPython -m pip install -r (Join-Path 'gyujto' 'requirements.txt') --quiet --disable-pip-version-check

if (-not $NincsBongeszo) {
    Write-Host "Böngésző-tartalék telepítése (ez elsőre pár perc)..." -ForegroundColor Cyan
    & $venvPython -m pip install playwright --quiet --disable-pip-version-check
    & $venvPython -m playwright install chromium
}

Write-Host ""
& $venvPython (Join-Path 'gyujto' 'receptgyujto.py') allapot
Write-Host ""

$gyujtArgs = @((Join-Path 'gyujto' 'receptgyujto.py'), 'gyujt')
if (-not $NincsKep)      { $gyujtArgs += '--kepek' }
if (-not $NincsBongeszo) { $gyujtArgs += '--bongeszo' }

Write-Host "Begyűjtés indul. Ez 5-15 perc, Ctrl+C-vel megszakítható," -ForegroundColor Cyan
Write-Host "és a script újraindításakor onnan folytatja." -ForegroundColor Cyan
Write-Host ""
& $venvPython @gyujtArgs

if ($CsakGyujtes) {
    Write-Host ""
    Write-Host "Begyűjtés kész. A beolvasztás kimaradt (-CsakGyujtes)." -ForegroundColor Green
    exit 0
}

Write-Host ""
Write-Host "Beolvasztás az index.html-be..." -ForegroundColor Cyan
& $venvPython (Join-Path 'gyujto' 'receptgyujto.py') beolvaszt

Write-Host ""
& $venvPython (Join-Path 'eszkozok' 'ellenoriz.py')

Write-Host ""
Write-Host "=== Kész ===" -ForegroundColor Green
Write-Host "A jelentés: gyujto\adat\jelentes.md (mi nem jött át és miért)"
Write-Host "Biztonsági mentés a korábbi állapotról: index.html.bak"
Write-Host ""
Write-Host "Feltöltés a weboldalra:" -ForegroundColor Cyan
if (Test-Path '.git') {
    Write-Host "  git add index.html"
    Write-Host '  git commit -m "Receptek szövege begyűjtve"'
    Write-Host "  git push"
} else {
    Write-Host "  Nyisd meg: https://github.com/baknandor/receptek"
    Write-Host "  Add file > Upload files, és húzd be az index.html-t, majd Commit changes."
}
Write-Host ""
