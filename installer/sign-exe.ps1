<#
.SYNOPSIS
  Code-signs JobPilotAI.exe (and the Setup .exe, if present) with YOUR
  code-signing certificate via signtool.exe.

  Signing cannot be fabricated: without a certificate this script only
  explains what to configure and exits 1. The shipped builds stay
  unsigned (Windows SmartScreen may warn: More info -> Run anyway)
  until a real certificate is supplied.

.EXAMPLE
  # From the Windows certificate store (thumbprint of a code-signing cert):
  powershell -File installer\sign-exe.ps1 -Thumbprint <YOURCERTTHUMBPRINT>

  # Or from a .pfx file (password via env var, never on the command line):
  $env:JP_SIGN_PFX_PASSWORD = '...'
  powershell -File installer\sign-exe.ps1 -PfxPath C:\path\to\cert.pfx

  Sign dist\JobPilotAI.exe BEFORE building the Inno Setup installer if
  you also want the installer itself signed (run again afterwards to
  sign release\JobPilotAI-v*-Setup.exe).
#>
param(
  [string]$Thumbprint,
  [string]$PfxPath,
  [string]$TimestampUrl = "http://timestamp.digicert.com"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

$signtool = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
  Sort-Object FullName -Descending | Select-Object -First 1
if (-not $signtool) {
  Write-Host "signtool.exe not found. Install the Windows 10/11 SDK (or Visual Studio build tools) which provides signtool."
  exit 1
}

$targets = @()
$exe = Join-Path $root "dist\JobPilotAI.exe"
if (Test-Path $exe) { $targets += $exe }
Get-ChildItem (Join-Path $root "release\JobPilotAI-v*-Setup.exe") -ErrorAction SilentlyContinue |
  ForEach-Object { $targets += $_.FullName }
if (-not $targets) { Write-Host "No binaries to sign (looked in dist\ and release\). Build first."; exit 1 }

$signArgs = @()
if ($Thumbprint) {
  $signArgs += @("/sha1", $Thumbprint)
} elseif ($PfxPath) {
  if (-not $env:JP_SIGN_PFX_PASSWORD) { Write-Host "Set `$env:JP_SIGN_PFX_PASSWORD first (do not pass the password on the command line)."; exit 1 }
  $signArgs += @("/f", $PfxPath, "/p", $env:JP_SIGN_PFX_PASSWORD)
} else {
  Write-Host 'No certificate configured - nothing signed (build stays unsigned).'
  Write-Host 'Get a code-signing certificate, install it into the Windows certificate store'
  Write-Host '(or use a .pfx), then re-run with -Thumbprint THUMBPRINT or -PfxPath FILE.'
  Write-Host 'Targets that would be signed:'
  $targets | ForEach-Object { Write-Host "  $_" }
  exit 1
}

foreach ($t in $targets) {
  Write-Host "Signing $t ..."
  & $signtool.FullName sign /fd SHA256 /tr $TimestampUrl /td SHA256 @signArgs $t
  if ($LASTEXITCODE -ne 0) { Write-Host "signtool failed for $t (exit $LASTEXITCODE)"; exit $LASTEXITCODE }
  & $signtool.FullName verify /pa $t | Out-String | Write-Host
}
Write-Host 'Done. Signed targets:'
$targets | ForEach-Object { Write-Host "  $_" }
