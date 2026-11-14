param(
    [string]$ModelRoot = 'D:\Ollama',
    [string]$OutputRoot = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T2_multiscenario\run_01'
)
$ErrorActionPreference = 'Stop'
$repo = 'D:\软件杯历史代码\53011976源码\ThreshCore代码'
$fixtureRoot = Join-Path $repo 'competition\aios-multiagent\fixtures_v2'
$toolRoot = Join-Path $repo 'competition\aios-multiagent\tools'
$ollamaExe = 'C:\Users\Administrator\AppData\Local\Programs\Ollama\ollama.exe'
if (Test-Path -LiteralPath $OutputRoot) { throw 'OutputRoot already exists; choose a fresh run directory' }
if (-not (Test-Path -LiteralPath $ollamaExe)) { throw 'Ollama executable was not found' }
if (-not (Test-Path -LiteralPath (Join-Path $ModelRoot 'manifests'))) { throw 'Ollama model root has no manifests' }
if (Get-NetTCPConnection -LocalPort 11435 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Port 11435 is occupied; inspect the owner before evaluation'
}
$gateway = Get-NetIPAddress -AddressFamily IPv4 | Where-Object InterfaceAlias -Match '^vEthernet \(WSL' |
    Select-Object -First 1 -ExpandProperty IPAddress
$kernel = 'http://127.0.0.1:8003'
$endpoint = "http://${gateway}:11435"
$status = Invoke-RestMethod -Uri "$kernel/integration/status" -TimeoutSec 5
if (-not $gateway -or $status.model_endpoint -ne $endpoint -or $status.write_enabled -ne $false) {
    throw 'Kernel identity or read-only boundary does not match the expected test environment'
}
$logs = Join-Path $env:LOCALAPPDATA 'ThreshCore\scenario-evaluation'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$ollama = $null
$failed = 0
try {
    $ollama = Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden -PassThru `
        -Environment @{ OLLAMA_HOST="${gateway}:11435"; OLLAMA_NUM_PARALLEL='4'; OLLAMA_MAX_LOADED_MODELS='1'; OLLAMA_MODELS=$ModelRoot } `
        -RedirectStandardOutput (Join-Path $logs 'ollama.out.log') -RedirectStandardError (Join-Path $logs 'ollama.err.log')
    $ready = $false
    for ($i=0; $i -lt 60; $i++) {
        if ($ollama.HasExited) { throw "Ollama exited with code $($ollama.ExitCode)" }
        try { $tags=Invoke-RestMethod -Uri "$endpoint/api/tags" -TimeoutSec 2; if (@($tags.models|Where-Object name -eq 'qwen2.5:7b').Count -gt 0) {$ready=$true;break} } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'qwen2.5:7b not ready on isolated endpoint' }
    $config = Select-String -Path (Join-Path $logs 'ollama.err.log') -Pattern 'server config' | Select-Object -First 1 -ExpandProperty Line
    if ($config -notmatch 'OLLAMA_NUM_PARALLEL:4(\s|])') { throw 'Ollama startup log did not verify NUM_PARALLEL=4' }
    New-Item -ItemType Directory -Path $OutputRoot | Out-Null
    $wslTools='/mnt/d/'+$toolRoot.Substring(3).Replace('\','/')
    $wslFixtures='/mnt/d/'+$fixtureRoot.Substring(3).Replace('\','/')
    foreach ($fixture in Get-ChildItem -LiteralPath $fixtureRoot -Directory | Sort-Object Name) {
        $wslInput=$wslFixtures+'/'+$fixture.Name+'/scenario.json'
        $wslOutput='/mnt/d/'+$OutputRoot.Substring(3).Replace('\','/')
        & wsl.exe -d Ubuntu-22.04 -- /home/dministrator/aios-minimal/.venv/bin/python `
            ($wslTools+'/scenario_runner.py') --fixture $wslInput --kernel $kernel --workers 4 --output-dir $wslOutput
        if ($LASTEXITCODE -ne 0) { $failed++ }
    }
    $scoreRoot=$OutputRoot+'_scores'
    $wslScore='/mnt/d/'+$scoreRoot.Substring(3).Replace('\','/')
    & wsl.exe -d Ubuntu-22.04 -- /home/dministrator/aios-minimal/.venv/bin/python `
        ($wslTools+'/score_scenarios.py') --fixtures-root $wslFixtures --runs-root $wslOutput --output-dir $wslScore
    if ($LASTEXITCODE -ne 0) { $failed++ }
    [pscustomobject]@{output=$OutputRoot; scores=$scoreRoot; failures=$failed; isolated_parallel=4} | ConvertTo-Json -Compress
    if ($failed) { throw "$failed scenario run(s) failed; their records and scores were retained" }
} finally {
    if ($ollama) {
        $owned=Get-CimInstance Win32_Process -Filter "ProcessId=$($ollama.Id)" -ErrorAction SilentlyContinue
        if ($owned -and $owned.ExecutablePath -eq $ollamaExe -and $owned.CommandLine -match 'serve') {
            Stop-Process -Id $ollama.Id -Force
            $ollama.WaitForExit(10000)|Out-Null
        }
    }
}
