param(
    [ValidateRange(1,20)][int]$Pairs = 5,
    [string]$ModelRoot = 'D:\Ollama'
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$ollamaExe = 'C:\Users\Administrator\AppData\Local\Programs\Ollama\ollama.exe'
if (-not (Test-Path -LiteralPath $ollamaExe)) { throw 'Ollama executable was not found' }
if (-not (Test-Path -LiteralPath (Join-Path $ModelRoot 'manifests'))) { throw 'Ollama model root has no manifests' }
if (Get-NetTCPConnection -LocalPort 11435 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Port 11435 is already occupied; inspect its owner before running the isolated fixture evaluation'
}
$gatewayAddress = Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.InterfaceAlias -match '^vEthernet \(WSL' } |
    Select-Object -First 1 -ExpandProperty IPAddress
if (-not $gatewayAddress) { throw 'Could not locate the Windows WSL gateway address' }
$kernel = 'http://127.0.0.1:8003'
$expectedEndpoint = "http://${gatewayAddress}:11435"
$kernelStatus = Invoke-RestMethod -Uri "$kernel/integration/status" -TimeoutSec 5
if ($kernelStatus.model_endpoint -ne $expectedEndpoint) {
    throw "Kernel endpoint mismatch: expected $expectedEndpoint, got $($kernelStatus.model_endpoint)"
}
$logDirectory = Join-Path $env:LOCALAPPDATA 'ThreshCore\aios-fixture-eval'
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$outLog = Join-Path $logDirectory 'ollama-np4.out.log'
$errLog = Join-Path $logDirectory 'ollama-np4.err.log'
$ollamaProc = $null
try {
    $ollamaProc = Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden -PassThru `
        -Environment @{ OLLAMA_HOST="${gatewayAddress}:11435"; OLLAMA_NUM_PARALLEL='4';
            OLLAMA_MAX_LOADED_MODELS='1'; OLLAMA_MODELS=$ModelRoot } `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog
    $ready = $false
    for ($attempt=0; $attempt -lt 60; $attempt++) {
        if ($ollamaProc.HasExited) { throw "Isolated Ollama exited with code $($ollamaProc.ExitCode)" }
        try {
            $tags = Invoke-RestMethod -Uri "$expectedEndpoint/api/tags" -TimeoutSec 2
            if (@($tags.models | Where-Object { $_.name -eq 'qwen2.5:7b' }).Count -eq 1) {
                $ready = $true
                break
            }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'Isolated Ollama did not expose qwen2.5:7b within 60 seconds' }
    $configLine = $null
    for ($attempt=0; $attempt -lt 15; $attempt++) {
        $configLine = Select-String -Path $errLog -Pattern 'server config' |
            Select-Object -First 1 -ExpandProperty Line
        if ($configLine -match 'OLLAMA_NUM_PARALLEL:4(\s|])') { break }
        Start-Sleep -Milliseconds 200
    }
    if (-not $configLine -or $configLine -notmatch 'OLLAMA_NUM_PARALLEL:4(\s|])') {
        throw 'Ollama startup log did not confirm OLLAMA_NUM_PARALLEL=4'
    }
    $scriptPath = (Join-Path $here 'fixture_eval.py').Replace('\','/')
    $fullWslScript = '/mnt/d/' + $scriptPath.Substring(3)
    & wsl.exe -d Ubuntu-22.04 -- /home/dministrator/aios-minimal/.venv/bin/python `
        $fullWslScript --kernel $kernel --pairs $Pairs
    if ($LASTEXITCODE -ne 0) { throw "Fixture evaluation failed ($LASTEXITCODE)" }
    [pscustomobject]@{ pairs=$Pairs; num_parallel=4; endpoint=$expectedEndpoint;
        ollama_config_confirmed=$true } | ConvertTo-Json -Compress
} finally {
    if ($ollamaProc) {
        $owned = Get-CimInstance Win32_Process -Filter "ProcessId=$($ollamaProc.Id)" -ErrorAction SilentlyContinue
        if ($owned -and $owned.ExecutablePath -eq $ollamaExe -and $owned.CommandLine -match 'serve') {
            Stop-Process -Id $ollamaProc.Id -Force
            $ollamaProc.WaitForExit(10000) | Out-Null
        }
    }
}
