param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{12}$')][string]$RunId,
    [string]$EvidenceRoot = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T3_host_injection'
)
$ErrorActionPreference = 'Stop'
$repo = 'D:\软件杯历史代码\53011976源码\ThreshCore代码'
$runRoot = Join-Path $EvidenceRoot $RunId
$fixtureEnv = Join-Path $runRoot 'fixture.env'
if (-not (Test-Path -LiteralPath $fixtureEnv)) { throw 'Inject the fixture first; fixture.env is missing' }
$envLines = Get-Content -LiteralPath $fixtureEnv
$fixture = @{}
foreach ($line in $envLines) { $key,$value = $line -split '=',2; $fixture[$key] = $value }
if ($fixture.run_id -ne $RunId -or $fixture.injection_status -ne 'failed_as_expected') { throw 'Fixture identity/status mismatch' }
$ollamaExe = 'C:\Users\Administrator\AppData\Local\Programs\Ollama\ollama.exe'
$modelRoot = 'D:\Ollama'
if (-not (Test-Path -LiteralPath $ollamaExe) -or -not (Test-Path -LiteralPath (Join-Path $modelRoot 'manifests'))) {
    throw 'Ollama executable or local model root missing'
}
if (Get-NetTCPConnection -LocalPort 11435 -State Listen -ErrorAction SilentlyContinue) { throw '11435 is occupied; inspect it and do not stop an unknown process' }
if (Get-NetTCPConnection -LocalPort 8004 -State Listen -ErrorAction SilentlyContinue) { throw '8004 is occupied; inspect it and do not stop an unknown process' }
$gateway = Get-NetIPAddress -AddressFamily IPv4 | Where-Object InterfaceAlias -Match '^vEthernet \(WSL' |
    Select-Object -First 1 -ExpandProperty IPAddress
if (-not $gateway) { throw 'WSL gateway IPv4 not found' }
$endpoint = "http://${gateway}:11435"
$ollamaOut = Join-Path $runRoot 'ollama.out.log'
$ollamaErr = Join-Path $runRoot 'ollama.err.log'
$ollama = Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden -PassThru `
    -Environment @{ OLLAMA_HOST="${gateway}:11435"; OLLAMA_NUM_PARALLEL='4'; OLLAMA_MAX_LOADED_MODELS='1'; OLLAMA_MODELS=$modelRoot } `
    -RedirectStandardOutput $ollamaOut -RedirectStandardError $ollamaErr
$ready = $false
for ($i=0; $i -lt 60; $i++) {
    if ($ollama.HasExited) { throw "isolated Ollama exited with code $($ollama.ExitCode)" }
    try {
        $tags = Invoke-RestMethod -Uri "$endpoint/api/tags" -TimeoutSec 2
        if (@($tags.models | Where-Object name -eq 'qwen2.5:7b').Count -gt 0) { $ready = $true; break }
    } catch { }
    Start-Sleep -Seconds 1
}
if (-not $ready) { throw 'qwen2.5:7b did not become available on isolated 11435' }
$configLine = Select-String -LiteralPath $ollamaErr -Pattern 'server config' | Select-Object -First 1 -ExpandProperty Line
if ($configLine -notmatch 'OLLAMA_NUM_PARALLEL:4(\s|])') { throw 'Ollama startup log does not verify OLLAMA_NUM_PARALLEL=4' }
$kernelRuns = Join-Path $runRoot 'kernel_8004'
New-Item -ItemType Directory -Force -Path $kernelRuns | Out-Null
$startScript = Join-Path $repo 'competition\aios-multiagent\integration\start_kernel_validation.sh'
$wslScript = '/mnt/d/' + $startScript.Substring(3).Replace('\','/')
$wslRuns = '/mnt/d/' + $kernelRuns.Substring(3).Replace('\','/')
$kernelOut = Join-Path $runRoot 'kernel_8004.out.log'
$kernelErr = Join-Path $runRoot 'kernel_8004.err.log'
$kernel = Start-Process -FilePath 'wsl.exe' -ArgumentList @('-d','Ubuntu-22.04','--','/usr/bin/env',
    'AIOS_INTEGRATION_PORT=8004',"AIOS_RUN_DIR=$wslRuns","AIOS_OLLAMA_HOST_OVERRIDE=$endpoint",
    'THRESHCORE_LINUX_MODE=1','THRESHCORE_INTEGRATION_BASE=http://127.0.0.1:8091/award-log',
    "THRESHCORE_FIXTURE_ROOT=$($fixture.mount | Split-Path -Parent)","THRESHCORE_LOG_PATH=$($fixture.log)",
    'bash',$wslScript) -WindowStyle Hidden -PassThru -RedirectStandardOutput $kernelOut -RedirectStandardError $kernelErr
$status = $null
for ($i=0; $i -lt 60; $i++) {
    if ($kernel.HasExited) { throw "validation Kernel launcher exited with code $($kernel.ExitCode); inspect $kernelErr" }
    try { $status = Invoke-RestMethod -Uri 'http://127.0.0.1:8004/integration/status' -TimeoutSec 2; break } catch { }
    Start-Sleep -Seconds 1
}
if (-not $status) { throw "Kernel 8004 did not start; inspect $kernelErr" }
if ($status.write_enabled -ne $false -or $status.model_endpoint -ne $endpoint -or 'service_fixture' -notin $status.actions) {
    throw 'Kernel status does not match the read-only T3 fixture contract'
}
$status | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $runRoot 'kernel_status.json') -Encoding UTF8
$info = [pscustomobject]@{run_id=$RunId;ollama_pid=$ollama.Id;kernel_wsl_launcher_pid=$kernel.Id;
    gateway=$gateway;ollama_endpoint=$endpoint;ollama_num_parallel=4;kernel_port=8004;
    kernel_run_dir=$kernelRuns;write_enabled=$status.write_enabled;actions=$status.actions;code_sha256=$status.code_sha256;ollama_startup_config=$configLine}
$info | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $runRoot 'environment.json') -Encoding UTF8
$info | ConvertTo-Json -Depth 8
