param(
    [ValidateSet('inject','snapshot','cleanup')][string]$Action,
    [string]$RunId = ([guid]::NewGuid().ToString('N').Substring(0,12)),
    [string]$EvidenceRoot = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T3_host_injection'
)
$ErrorActionPreference = 'Stop'
if ($RunId -notmatch '^[0-9a-f]{12}$') { throw 'RunId must be exactly 12 lowercase hex characters' }
$repo = 'D:\软件杯历史代码\53011976源码\ThreshCore代码'
$script = Join-Path $repo 'competition\aios-multiagent\integration\t3_host_fixture.sh'
$runRoot = Join-Path $EvidenceRoot $RunId
if ($Action -eq 'inject') {
    if (Test-Path -LiteralPath $runRoot) { throw 'Evidence run directory already exists; use a fresh RunId' }
    New-Item -ItemType Directory -Path $runRoot | Out-Null
} else {
    if (-not (Test-Path -LiteralPath (Join-Path $runRoot 'fixture.env'))) {
        throw 'No matching prior fixture record; cleanup/snapshot refused'
    }
    $record = Get-Content -LiteralPath (Join-Path $runRoot 'fixture.env') -Raw
    if ($record -notmatch "(?m)^run_id=$RunId$") { throw 'Fixture evidence RunId mismatch' }
}
$wslScript = '/mnt/d/' + $script.Substring(3).Replace('\','/')
$wslOut = '/mnt/d/' + $runRoot.Substring(3).Replace('\','/')
wsl.exe -d Ubuntu-22.04 -u root -- bash $wslScript $Action $RunId $wslOut
if ($LASTEXITCODE -ne 0) { throw "WSL fixture action failed with exit code $LASTEXITCODE; see $runRoot" }
$fixture = @{}
if (Test-Path -LiteralPath (Join-Path $runRoot 'fixture.env')) {
    Get-Content -LiteralPath (Join-Path $runRoot 'fixture.env') | ForEach-Object { $k,$v=$_ -split '=',2; $fixture[$k]=$v }
}
[pscustomobject]@{action=$Action;run_id=$RunId;evidence=$runRoot;mount=$fixture.mount;unit="tc_t3_$RunId.service"} | ConvertTo-Json -Compress
