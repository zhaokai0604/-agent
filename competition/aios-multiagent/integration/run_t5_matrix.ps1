param(
    [string]$EvidenceRoot = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T5_benchmark',
    [string]$TokenFile = 'D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T4_role_acl_attempt_02\private_role_token.txt',
    [int]$Trials = 10
)
$ErrorActionPreference='Stop'
if($Trials -lt 10){throw 'T5 requires at least ten repetitions per scenario/condition'}
if(Get-Variable PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue){$PSNativeCommandUseErrorActionPreference=$false}
$kernel='http://127.0.0.1:8006'
$status=Invoke-RestMethod "$kernel/integration/status" -TimeoutSec 5
if($status.write_enabled -ne $false -or $status.role_acl_enabled -ne $true){throw 'T5 Kernel must be role-ACL enabled and read-only'}
$t3Root='D:\软件杯历史代码\53011976源码\ThreshCore代码\competition\aios-multiagent\validation_20261107\T3_host_injection\202611070003'
$ollamaLog=Join-Path $t3Root 'ollama.err.log'
$configLine=Select-String -LiteralPath $ollamaLog -Pattern 'server config'|Select-Object -First 1 -ExpandProperty Line
if($configLine -notmatch 'OLLAMA_NUM_PARALLEL:4(\s|])'){throw 'Ollama startup log does not prove NUM_PARALLEL=4'}
if(-not(Test-Path -LiteralPath $TokenFile)){throw 'T5 role registration token file is missing'}
$runsRoot=Join-Path $EvidenceRoot 'runs'
if(Test-Path -LiteralPath $runsRoot){throw 'T5 runs directory already exists; evidence will not be overwritten'}
New-Item -ItemType Directory -Path $runsRoot|Out-Null
$fixturesRoot=Join-Path (Split-Path $PSScriptRoot -Parent) 'fixtures_v2'
$fixtures=Get-ChildItem -LiteralPath $fixturesRoot -Directory|Sort-Object Name
if($fixtures.Count -ne 3){throw "Expected 3 labeled scenarios, found $($fixtures.Count)"}
$runner=Join-Path $PSScriptRoot 'run_t5_case.sh'
$wslRunner='/mnt/d/'+$runner.Substring(3).Replace('\','/')
$wslToken='/mnt/d/'+(Resolve-Path -LiteralPath $TokenFile).Path.Substring(3).Replace('\','/')
$warmupDir=Join-Path $EvidenceRoot 'warmup'; New-Item -ItemType Directory -Path $warmupDir|Out-Null
$warmupScript='/mnt/d/'+(Join-Path $PSScriptRoot 'run_t5_warmup.sh').Substring(3).Replace('\','/')
$warmupOutput='/mnt/d/'+(Join-Path $warmupDir 'warmup.json').Substring(3).Replace('\','/')
$warmupConsole=& wsl.exe -d Ubuntu-22.04 -- bash $warmupScript $wslToken $kernel $warmupOutput 2>&1
$warmupExit=$LASTEXITCODE
$warmupConsole|Out-File -LiteralPath (Join-Path $warmupDir 'console.txt') -Encoding UTF8
if($warmupExit -ne 0){throw 'Recorded model warmup failed; no measured trials started'}
$conditions=@('single','multi1','multi4')
$plan=[pscustomobject]@{created_at=(Get-Date).ToString('o');trials_per_group=$Trials;scenario_count=$fixtures.Count;
    conditions=$conditions;measurement_groups=$fixtures.Count*$conditions.Count;expected_runs=$fixtures.Count*$conditions.Count*$Trials;
    interleaving='within each scenario and trial, rotate condition order by (trial+scenario index) mod 3';
    warmup='one successful AIOS model call, separately recorded and excluded from timing groups'}
$plan|ConvertTo-Json -Depth 5|Set-Content -LiteralPath (Join-Path $EvidenceRoot 'matrix_plan.json') -Encoding UTF8
$sequence=0;$runnerFailures=0
foreach($trial in 1..$Trials){
    for($s=0;$s -lt $fixtures.Count;$s++){
        $fixture=Get-Content -LiteralPath (Join-Path $fixtures[$s].FullName 'scenario.json') -Raw|ConvertFrom-Json
        $offset=(($trial+$s-2)%3+3)%3
        for($step=0;$step -lt 3;$step++){
            $condition=$conditions[($offset+$step)%3]
            $trialName='{0:D2}' -f $trial
            $output=Join-Path $runsRoot (Join-Path $fixture.scenario_id (Join-Path "trial_$trialName" $condition))
            if(Test-Path -LiteralPath $output){throw "Evidence output exists; refusing overwrite: $output"}
            New-Item -ItemType Directory -Path $output -Force|Out-Null
            $wslFixture='/mnt/d/'+(Join-Path $fixtures[$s].FullName 'scenario.json').Substring(3).Replace('\','/')
            $wslOut='/mnt/d/'+$output.Substring(3).Replace('\','/')
            $console=& wsl.exe -d Ubuntu-22.04 -- bash $wslRunner $wslToken $wslFixture $wslOut $kernel $condition $trial 2>&1
            $exitCode=$LASTEXITCODE
            $console|Out-File -LiteralPath (Join-Path $output 'console.txt') -Encoding UTF8
            if($exitCode -ne 0){$runnerFailures++}
            $record=Get-ChildItem -LiteralPath $output -Filter 'live-workflow-*.json' -File|Select-Object -First 1
            $sequence++
            Write-Output "T5 $sequence/$($plan.expected_runs) $($fixture.scenario_id) $condition trial=$trial exit=$exitCode record=$($record.Name)"
        }
    }
}
$records=Get-ChildItem -LiteralPath $runsRoot -Filter 'live-workflow-*.json' -File -Recurse
$execution=[pscustomobject]@{finished_at=(Get-Date).ToString('o');expected_runs=$plan.expected_runs;
    record_count=$records.Count;runner_nonzero_count=$runnerFailures;groups_expected=$plan.measurement_groups;
    status=if($records.Count -eq $plan.expected_runs){'all_records_present'}else{'records_missing'}}
$execution|ConvertTo-Json -Depth 6|Set-Content -LiteralPath (Join-Path $EvidenceRoot 'matrix_execution.json') -Encoding UTF8
$execution|ConvertTo-Json -Depth 6
if($records.Count -ne $plan.expected_runs){throw 'Some T5 run records are missing; all console outputs remain retained'}
