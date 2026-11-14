param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{12}$')][string]$RunId,
    [int]$FirstTrial = 2,
    [int]$LastTrial = 10,
    [string]$EvidenceRoot = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T3_host_injection'
)
$ErrorActionPreference = 'Stop'
if ($FirstTrial -lt 1 -or $LastTrial -lt $FirstTrial) { throw 'Invalid trial interval' }
if (Get-Variable PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false
}
$runRoot = Join-Path $EvidenceRoot $RunId
$fixture = @{}
Get-Content -LiteralPath (Join-Path $runRoot 'fixture.env') | ForEach-Object {
    $key,$value = $_ -split '=',2; $fixture[$key] = $value
}
if ($fixture.run_id -ne $RunId -or $fixture.mount -notmatch '^/home/dministrator/threshcore-g1fresh_a/logs/threshcore-t3-[0-9a-f]{12}$') {
    throw 'Fixture id or allowlisted tmpfs mount path mismatch'
}
$status = Invoke-RestMethod 'http://127.0.0.1:8004/integration/status' -TimeoutSec 5
if ($status.write_enabled -ne $false -or 'service_fixture' -notin $status.actions) { throw 'Kernel is not the read-only T3 validation instance' }
$runsRoot = Join-Path $runRoot 'runs'
New-Item -ItemType Directory -Force -Path $runsRoot | Out-Null
$ledger = Join-Path $runsRoot 'trial_ledger.jsonl'
$python = '/home/dministrator/aios-minimal/.venv/bin/python'
$workflow = '/mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/live_workflow.py'
for ($i=$FirstTrial; $i -le $LastTrial; $i++) {
    $trial = '{0:D2}' -f $i
    $trialDir = Join-Path $runsRoot "trial_$trial"
    if (Test-Path -LiteralPath $trialDir) { throw "trial_$trial exists; refusing to overwrite evidence" }
    New-Item -ItemType Directory -Path $trialDir | Out-Null
    $wslOut = '/mnt/d/' + $trialDir.Substring(3).Replace('\','/')
    $console = & wsl.exe -d Ubuntu-22.04 -- $python $workflow --kernel http://127.0.0.1:8004 --workers 4 `
        --fixture-mount $fixture.mount --service-unit $fixture.unit --output-dir $wslOut 2>&1
    $exitCode = $LASTEXITCODE
    $console | Out-File -LiteralPath (Join-Path $trialDir 'console.txt') -Encoding UTF8
    $recordFile = Get-ChildItem -LiteralPath $trialDir -Filter 'live-workflow-*.json' -File | Select-Object -First 1
    $row = [ordered]@{trial=$i;exit_code=$exitCode;record=$null;status='missing_record';duration_seconds=$null;
        model_calls=$null;retries=$null;schema_errors=$null;root_chain='missing_record';failure_reason=$null}
    if ($recordFile) {
        $j = Get-Content -LiteralPath $recordFile.FullName -Raw | ConvertFrom-Json
        $row.record = $recordFile.Name
        $row.status = $j.status
        if ($null -ne $j.started_at -and $null -ne $j.finished_at) { $row.duration_seconds = [math]::Round(($j.finished_at-$j.started_at),3) }
        $calls = @(); $taskCounts = @{}
        if ($j.agents) {
            foreach ($agentProperty in $j.agents.PSObject.Properties) {
                foreach ($call in $agentProperty.Value.llm_calls) {
                    $calls += $call
                    $key = $agentProperty.Name + ':' + $call.task_id
                    if (-not $taskCounts.ContainsKey($key)) { $taskCounts[$key]=0 }
                    $taskCounts[$key]++
                }
            }
        }
        $row.model_calls = $calls.Count
        $row.retries = ($taskCounts.Values | ForEach-Object { [math]::Max(0,$_ - 1) } | Measure-Object -Sum).Sum
        if ($null -eq $row.retries) { $row.retries = 0 }
        $row.schema_errors = @($calls | Where-Object validation_status -eq 'REJECTED').Count
        if ($j.final.fixture_root_cause_chain) { $row.root_chain = $j.final.fixture_root_cause_chain.status }
        if ($j.events) { $row.failure_reason = (@($j.events | Where-Object event -eq 'FAILED' | ForEach-Object error) -join '; ') }
        elseif ($j.error) { $row.failure_reason = $j.error }
    }
    $json = $row | ConvertTo-Json -Compress -Depth 8
    Add-Content -LiteralPath $ledger -Value $json -Encoding UTF8
    Write-Output "T3 trial $trial status=$($row.status) root_chain=$($row.root_chain) model_calls=$($row.model_calls) retries=$($row.retries) schema_errors=$($row.schema_errors) exit=$exitCode"
}
