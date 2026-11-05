param([string]$BindAddress = '172.23.0.1')
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$runDir = Join-Path $env:LOCALAPPDATA 'ThreshCore/aios-integration'
New-Item -ItemType Directory -Path $runDir -Force | Out-Null
if (Get-NetTCPConnection -LocalPort 8088 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Port 8088 is already listening; inspect the existing service first.'
}
$javaArgs = @('-Xms256m', '-Xmx1024m', '-jar', 'target/award-log-1.0-SNAPSHOT.jar',
    "--server.address=$BindAddress", '--server.port=8088', '--app.management.enabled=false',
    '--spring.datasource.url=jdbc:mysql://127.0.0.1:3306/threshcore_aios_20261105?useUnicode=true&characterEncoding=utf-8&useSSL=false&serverTimezone=Asia/Shanghai&allowPublicKeyRetrieval=true',
    '--spring.flyway.enabled=true', '--ops.patrol.enabled=false', '--ops.auto-remediation.enabled=false',
    '--agent.autonomous.enabled=false', '--knowledge.enabled=false', '--knowledge.seed-on-startup=false',
    '--log.collector.enabled=false')
$process = Start-Process java.exe -ArgumentList $javaArgs -WorkingDirectory $repo -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $runDir 'backend.stdout.log') `
    -RedirectStandardError (Join-Path $runDir 'backend.stderr.log') -PassThru
$process.Id | Set-Content (Join-Path $runDir 'backend.pid')
Write-Output "PID=$($process.Id) BASE=http://${BindAddress}:8088/award-log"
