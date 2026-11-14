param(
    [Parameter(Mandatory=$true)][ValidateSet(1,2,4)][int]$NumParallel,
    [int]$Pairs = 5,
    [int[]]$OutputLimits = @(64,256),
    [string]$ModelRoot = 'D:\Ollama'
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$ollamaExe = 'C:\Users\Administrator\AppData\Local\Programs\Ollama\ollama.exe'
if (-not (Test-Path -LiteralPath $ollamaExe)) { throw 'Ollama executable was not found' }
if (-not (Test-Path -LiteralPath (Join-Path $ModelRoot 'manifests'))) { throw 'Ollama model root has no manifests' }
if (Get-NetTCPConnection -LocalPort 11435 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Port 11435 is already occupied; inspect its owner before running the isolated matrix server'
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
$logDirectory = Join-Path $env:LOCALAPPDATA 'ThreshCore\aios-matrix'
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$outLog = Join-Path $logDirectory "ollama-np$NumParallel.out.log"
$errLog = Join-Path $logDirectory "ollama-np$NumParallel.err.log"
$ollamaProc = $null
try {
    $ollamaProc = Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden -PassThru `
        -Environment @{ OLLAMA_HOST="${gatewayAddress}:11435"; OLLAMA_NUM_PARALLEL="$NumParallel";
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
        $configLine = Select-String -Path $errLog -Pattern 'server config' | Select-Object -First 1 -ExpandProperty Line
        if ($configLine -match "OLLAMA_NUM_PARALLEL:$NumParallel(\s|])") { break }
        Start-Sleep -Milliseconds 200
    }
    if (-not $configLine -or $configLine -notmatch "OLLAMA_NUM_PARALLEL:$NumParallel(\s|])") {
        throw 'Ollama startup log did not confirm the requested OLLAMA_NUM_PARALLEL'
    }
    foreach ($outputLimit in $OutputLimits) {
        if ($outputLimit -notin @(64,256)) { throw "Unsupported output limit: $outputLimit" }
        $scriptPath = (Join-Path $here 'benchmark_matrix_cell.py').Replace('\','/')
        $fullWslScript = '/mnt/d/' + $scriptPath.Substring(3)
        & wsl.exe -d Ubuntu-22.04 -- /home/dministrator/aios-minimal/.venv/bin/python `
            $fullWslScript --kernel $kernel --num-parallel $NumParallel `
            --output-tokens $outputLimit --pairs $Pairs
        if ($LASTEXITCODE -ne 0) { throw "Matrix cell np=$NumParallel output=$outputLimit failed ($LASTEXITCODE)" }
    }
    [pscustomobject]@{ num_parallel=$NumParallel; pairs=$Pairs; output_limits=$OutputLimits;
        ollama_config_line_has_parallel=$true; endpoint=$expectedEndpoint } | ConvertTo-Json -Compress
} finally {
    if ($ollamaProc) {
        $owned = Get-CimInstance Win32_Process -Filter "ProcessId=$($ollamaProc.Id)" -ErrorAction SilentlyContinue
        if ($owned -and $owned.ExecutablePath -eq $ollamaExe -and $owned.CommandLine -match 'serve') {
            Stop-Process -Id $ollamaProc.Id -Force
            $ollamaProc.WaitForExit(10000) | Out-Null
        }
    }
}
