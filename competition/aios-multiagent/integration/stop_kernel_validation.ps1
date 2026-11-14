param(
    [Parameter(Mandatory=$true)][ValidateSet(8004,8005,8006,8007)][int]$KernelPort,
    [Parameter(Mandatory=$true)][string]$RunDir
)
$ErrorActionPreference = 'Stop'
$resolved = (Resolve-Path -LiteralPath $RunDir).Path
if (-not $resolved.StartsWith('D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\')) {
    throw 'RunDir must remain inside validation_20261107'
}
$wslRun = '/mnt/d/' + $resolved.Substring(3).Replace('\','/')
wsl.exe -d Ubuntu-22.04 -u root -- bash /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/stop_kernel_validation.sh $KernelPort $wslRun
if ($LASTEXITCODE -ne 0) { throw "safe Kernel stop failed with exit code $LASTEXITCODE" }
