param([ValidateSet('fixture','live')][string]$Profile = 'fixture')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    & wsl.exe -d Ubuntu-24.04 --exec bash scripts/start.sh $Profile
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
