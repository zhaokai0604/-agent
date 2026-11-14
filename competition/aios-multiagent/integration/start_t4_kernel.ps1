param(
    [string]$EvidenceRoot = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T4_role_acl',
    [string]$OllamaEndpoint = 'http://172.23.0.1:11435'
)
$ErrorActionPreference = 'Stop'
$repo = 'D:\软件杯历史代码\53011976源码\ThreshCore代码'
if (-not (Test-Path -LiteralPath $EvidenceRoot)) { New-Item -ItemType Directory -Path $EvidenceRoot | Out-Null }
$tokenPath = Join-Path $EvidenceRoot 'private_role_token.txt'
if (-not (Test-Path -LiteralPath $tokenPath)) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
    [Convert]::ToHexString($bytes).ToLowerInvariant() | Set-Content -LiteralPath $tokenPath -NoNewline -Encoding ASCII
}
$token = (Get-Content -LiteralPath $tokenPath -Raw).Trim()
if ($token -notmatch '^[0-9a-f]{64}$') { throw 'Role registration token is malformed' }
$ollamaListener = Get-NetTCPConnection -LocalPort 11435 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $ollamaListener -or $ollamaListener.LocalAddress -ne ([uri]$OllamaEndpoint).Host) { throw 'Expected isolated Ollama endpoint is not listening' }
if (Get-NetTCPConnection -LocalPort 8005 -State Listen -ErrorAction SilentlyContinue) { throw '8005 is occupied; no process was stopped' }
$runDir = Join-Path $EvidenceRoot 'kernel_8005'
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$startScript = Join-Path $repo 'competition\aios-multiagent\integration\start_kernel_validation.sh'
$wslScript = '/mnt/d/' + $startScript.Substring(3).Replace('\','/')
$wslRunDir = '/mnt/d/' + $runDir.Substring(3).Replace('\','/')
$out = Join-Path $EvidenceRoot 'kernel_8005.out.log'
$err = Join-Path $EvidenceRoot 'kernel_8005.err.log'
$tokenEnv = "AIOS_ROLE_REGISTRATION_TOKEN=$token"
$kernel = Start-Process -FilePath 'wsl.exe' -ArgumentList @('-d','Ubuntu-22.04','--','/usr/bin/env',
    'AIOS_INTEGRATION_PORT=8005',"AIOS_RUN_DIR=$wslRunDir","AIOS_OLLAMA_HOST_OVERRIDE=$OllamaEndpoint",
    $tokenEnv,'THRESHCORE_LINUX_MODE=1',
    'THRESHCORE_INTEGRATION_BASE=http://127.0.0.1:8091/award-log',
    'bash',$wslScript) -WindowStyle Hidden -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
$status = $null
for ($i=0; $i -lt 60; $i++) {
    if ($kernel.HasExited) { throw "Kernel launcher exited $($kernel.ExitCode); inspect $err" }
    try { $status = Invoke-RestMethod 'http://127.0.0.1:8005/integration/status' -TimeoutSec 2; break } catch { }
    Start-Sleep -Seconds 1
}
if (-not $status) { throw "Kernel 8005 did not become ready; inspect $err" }
if ($status.write_enabled -ne $false -or $status.role_acl_enabled -ne $true -or
    $status.model_endpoint -ne $OllamaEndpoint -or $status.backend -ne 'http://127.0.0.1:8091/award-log') {
    throw 'Kernel 8005 does not match the isolated read-only role ACL environment'
}
$status | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $EvidenceRoot 'kernel_status.json') -Encoding UTF8
$info = [pscustomobject]@{kernel_port=8005;kernel_wsl_launcher_pid=$kernel.Id;kernel_run_dir=$runDir;
    ollama_endpoint=$OllamaEndpoint;role_acl_enabled=$true;write_enabled=$false;
    role_token_sha256=(Get-FileHash -LiteralPath $tokenPath -Algorithm SHA256).Hash;
    kernel_sha256=$status.code_sha256;backend=$status.backend}
$info | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $EvidenceRoot 'environment.json') -Encoding UTF8
$info | ConvertTo-Json -Depth 8
