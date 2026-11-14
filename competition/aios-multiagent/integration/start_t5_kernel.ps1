param(
    [string]$EvidenceRoot = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T5_benchmark',
    [string]$TokenFile = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T4_role_acl_attempt_02\private_role_token.txt',
    [string]$OllamaEndpoint = 'http://172.23.0.1:11435'
)
$ErrorActionPreference = 'Stop'
$repo='D:\软件杯历史代码\53011976源码\ThreshCore代码'
if (-not (Test-Path -LiteralPath $EvidenceRoot)) { New-Item -ItemType Directory -Path $EvidenceRoot | Out-Null }
if (-not (Test-Path -LiteralPath $TokenFile)) { throw 'Role registration token file missing' }
if (Get-NetTCPConnection -LocalPort 8006 -State Listen -ErrorAction SilentlyContinue) { throw '8006 is occupied; no process was stopped' }
$ollama=Get-NetTCPConnection -LocalPort 11435 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $ollama -or $ollama.LocalAddress -ne ([uri]$OllamaEndpoint).Host) { throw 'Isolated Ollama on 11435 is not listening at the required address' }
$token=(Get-Content -LiteralPath $TokenFile -Raw).Trim()
if ($token -notmatch '^[0-9a-f]{64}$') { throw 'Malformed role registration token' }
$runDir=Join-Path $EvidenceRoot 'kernel_8006'
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$startScript=Join-Path $repo 'competition\aios-multiagent\integration\start_kernel_validation.sh'
$wslScript='/mnt/d/'+$startScript.Substring(3).Replace('\','/')
$wslRuns='/mnt/d/'+$runDir.Substring(3).Replace('\','/')
$tokenEnv="AIOS_ROLE_REGISTRATION_TOKEN=$token"
$out=Join-Path $EvidenceRoot 'kernel_8006.out.log'; $err=Join-Path $EvidenceRoot 'kernel_8006.err.log'
$kernel=Start-Process -FilePath 'wsl.exe' -ArgumentList @('-d','Ubuntu-22.04','--','/usr/bin/env',
    'AIOS_INTEGRATION_PORT=8006',"AIOS_RUN_DIR=$wslRuns","AIOS_OLLAMA_HOST_OVERRIDE=$OllamaEndpoint",$tokenEnv,
    'THRESHCORE_LINUX_MODE=1','THRESHCORE_INTEGRATION_BASE=http://127.0.0.1:8091/award-log',
    'THRESHCORE_FIXTURE_ROOT=/home/dministrator/threshcore-g1fresh_a',
    'THRESHCORE_LOG_PATH=/home/dministrator/threshcore-g1fresh_a/logs/backend.log','bash',$wslScript) `
    -WindowStyle Hidden -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
$status=$null
for($i=0;$i -lt 60;$i++){
    if($kernel.HasExited){throw "Kernel exited $($kernel.ExitCode); inspect $err"}
    try{$status=Invoke-RestMethod 'http://127.0.0.1:8006/integration/status' -TimeoutSec 2;break}catch{}
    Start-Sleep -Seconds 1
}
if(-not $status){throw "Kernel 8006 not ready; inspect $err"}
if($status.write_enabled -ne $false -or $status.role_acl_enabled -ne $true -or $status.model_endpoint -ne $OllamaEndpoint){throw 'T5 Kernel status mismatch'}
$status|ConvertTo-Json -Depth 10|Set-Content -LiteralPath (Join-Path $EvidenceRoot 'kernel_status.json') -Encoding UTF8
$info=[pscustomobject]@{kernel_port=8006;kernel_wsl_launcher_pid=$kernel.Id;kernel_run_dir=$runDir;
    ollama_endpoint=$OllamaEndpoint;ollama_num_parallel=4;context_length=4096;model='qwen2.5:7b';
    backend=$status.backend;role_acl_enabled=$status.role_acl_enabled;write_enabled=$status.write_enabled;
    kernel_sha256=$status.code_sha256;role_token_sha256=(Get-FileHash -LiteralPath $TokenFile -Algorithm SHA256).Hash;
    log_path='/home/dministrator/threshcore-g1fresh_a/logs/backend.log'}
$info|ConvertTo-Json -Depth 8|Set-Content -LiteralPath (Join-Path $EvidenceRoot 'environment.json') -Encoding UTF8
$info|ConvertTo-Json -Depth 8
