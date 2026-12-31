# Downloads the official 64-bit liblouis release (github.com/liblouis/liblouis), checks its
# SHA-256 and puts liblouis.dll and the braille tables into the Dest folder (data\liblouis).
# Called by build.cmd; Sharada Reader brings its own liblouis and never borrows NVDA's.
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$Sha256,
    [Parameter(Mandatory = $true)][string]$Dest
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("sharada-liblouis-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    $zip = Join-Path $tmp 'liblouis.zip'
    $url = "https://github.com/liblouis/liblouis/releases/download/v$Version/liblouis-$Version-win64.zip"
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    $hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $Sha256.ToLower()) { throw "liblouis-$Version-win64.zip has the SHA-256 $hash, expected $Sha256" }
    $x = Join-Path $tmp 'x'
    Expand-Archive -Path $zip -DestinationPath $x -Force
    $dll = Get-ChildItem $x -Recurse -Filter liblouis.dll | Select-Object -First 1
    $tables = Get-ChildItem $x -Recurse -Directory -Filter tables |
        Where-Object { Test-Path (Join-Path $_.FullName 'en-us-g2.ctb') } | Select-Object -First 1
    if (-not $dll -or -not $tables) { throw "liblouis.dll or the tables folder is missing in $url" }
    if (Test-Path $Dest) { Remove-Item $Dest -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    Copy-Item $dll.FullName $Dest
    Copy-Item $tables.FullName (Join-Path $Dest 'tables') -Recurse
    [IO.File]::WriteAllText((Join-Path $Dest 'VERSION.txt'), $Version)
    "liblouis ${Version}: $((Get-ChildItem (Join-Path $Dest 'tables')).Count) files in $Dest\tables"
}
finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
