param([string]$WslIntegrationPath = '/mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration')
$ErrorActionPreference = 'Stop'
$route = wsl.exe -d Ubuntu-22.04 -- ip route 2>$null
$default = $route | Where-Object { $_ -match '^default via ' } | Select-Object -First 1
if (-not $default) { throw 'Cannot identify WSL gateway' }
$gateway = ($default -split '\s+')[2]
$runDir = Join-Path $env:LOCALAPPDATA 'ThreshCore/aios-integration'
$listener = Get-NetTCPConnection -LocalPort 8088 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    $pidFile = Join-Path $runDir 'backend.pid'
    $owned = $false
    if (Test-Path $pidFile) {
        $launcherId = [int](Get-Content $pidFile)
        foreach ($ownerId in @($listener.OwningProcess)) {
            $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId"
            if (($ownerId -eq $launcherId -or $owner.ParentProcessId -eq $launcherId) -and
                $owner.CommandLine -match 'award-log-1.0-SNAPSHOT.jar') { $owned = $true }
        }
    }
    if (-not $owned) {
        throw 'An unrelated service owns port 8088; inspect it before proceeding.'
    }
} else { & (Join-Path $PSScriptRoot 'start_backend.ps1') -BindAddress $gateway }
$backendReady = $false
for ($i=0; $i -lt 30; $i++) {
    try { $health = Invoke-RestMethod "http://${gateway}:8088/award-log/actuator/health" -TimeoutSec 2
          if ($health.status -eq 'UP') { $backendReady = $true; break } } catch { }
    Start-Sleep -Seconds 1
}
if (-not $backendReady) { throw 'Backend not healthy; inspect backend log' }
function Get-IntegrationStatus {
    $raw = wsl.exe -d Ubuntu-22.04 -- curl -fsS --max-time 2 http://127.0.0.1:8001/integration/status 2>$null
    try { return ($raw | ConvertFrom-Json) } catch { return $null }
}
$status = Get-IntegrationStatus
if ($status.integration -ne 'threshcore-readonly-v1') {
    $args = @('-d', 'Ubuntu-22.04', '--', 'bash', "$WslIntegrationPath/start_kernel.sh")
    Start-Process wsl.exe -ArgumentList $args -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $runDir 'kernel.stdout.log') `
        -RedirectStandardError (Join-Path $runDir 'kernel.stderr.log') | Out-Null
    for ($i=0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        $status = Get-IntegrationStatus
        if ($status.integration -eq 'threshcore-readonly-v1') { break }
    }
}
if ($status.integration -ne 'threshcore-readonly-v1') { throw 'Integration Kernel not ready; inspect kernel log' }
$status | ConvertTo-Json -Depth 3
