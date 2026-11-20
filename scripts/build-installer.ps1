param(
    [string]$Iscc = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    [string]$Rc
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
if (-not (Test-Path -LiteralPath $Iscc)) { throw "Inno Setup 6.7 以降の ISCC.exe を -Iscc で指定してください。" }
if (-not $Rc) {
    $sdk = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Directory |
        Where-Object Name -Match '^10\.' | Sort-Object Name -Descending | Select-Object -First 1
    $Rc = Join-Path $sdk.FullName 'x64\rc.exe'
}
if (-not (Test-Path -LiteralPath $Rc)) { throw 'Windows SDK の rc.exe を -Rc で指定してください。' }

Push-Location $root
try {
    $build = Join-Path $root 'build'
    $stage = Join-Path $build 'stage'
    # Recreate only this script's staging directory so stale application files cannot ship.
    if (Test-Path -LiteralPath $stage) {
        $resolved = (Resolve-Path -LiteralPath $stage).Path
        if ($resolved -ne (Join-Path $root 'build\stage')) { throw "Unexpected staging path: $resolved" }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
    New-Item -ItemType Directory -Force $stage | Out-Null
    & "$PSScriptRoot/make-icon.ps1"
    & npm.cmd --prefix frontend ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'npm ci failed' }
    & npm.cmd --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
    Push-Location launcher
    try {
        & $Rc /nologo /fo "$(Join-Path $build 'stemdeck.res')" stemdeck.rc
        if ($LASTEXITCODE -ne 0) { throw 'Resource compilation failed' }
    } finally { Pop-Location }
    & rustc --edition 2024 -C opt-level=s -C strip=symbols -C panic=abort -C target-feature=+crt-static -C "link-arg=$(Join-Path $build 'stemdeck.res')" launcher/main.rs -o "$build/StemDeck.exe"
    if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed' }
    New-Item -ItemType Directory -Force "$stage/backend", "$stage/frontend", "$stage/assets" | Out-Null
    Copy-Item "$build/StemDeck.exe" $stage
    Copy-Item backend/*.py "$stage/backend"
    Copy-Item frontend/dist "$stage/frontend" -Recurse
    Copy-Item assets/stemdeck.ico "$stage/assets"
    Copy-Item pyproject.toml, uv.lock $stage
    Copy-Item (Get-Command uv.exe -ErrorAction Stop).Source "$stage/uv.exe"
    $bootstrapper = Join-Path $build 'MicrosoftEdgeWebview2Setup.exe'
    if (-not (Test-Path -LiteralPath $bootstrapper)) {
        Invoke-WebRequest 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $bootstrapper
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $bootstrapper
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation,') {
        throw 'WebView2 bootstrapper must have a valid Microsoft signature.'
    }
    $version = (Select-String '^version = "([^"]+)"' pyproject.toml).Matches[0].Groups[1].Value
    & $Iscc /Q "/DAppVersion=$version" installer/stemdeck.iss
    if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed' }
    $artifact = Get-Item "dist/StemDeck-$version-Setup.exe"
    $hash = (Get-FileHash $artifact.FullName -Algorithm SHA256).Hash
    "$hash *$($artifact.Name)" | Set-Content "$($artifact.FullName).sha256" -Encoding ascii
    Write-Output "Installer: $($artifact.FullName) ($($artifact.Length) bytes)"
    Write-Output "SHA256: $hash"
} finally { Pop-Location }
