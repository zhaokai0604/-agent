"""Read-only inventory of legacy workflow/benchmark evidence; stdlib only.

Unknown counters stay null. Kernel identity alone is never a full code version.
Outputs require a new directory, and source bytes are verified after reading.
"""
import argparse
import csv
from datetime import datetime, timezone, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import statistics

PATTERNS = ('live-workflow-*.json', 'fixture-workflow-*.json',
            'fixture-eval-*.json', 'benchmark*.json', 'matrix-*.json')
SCHEMA = re.compile(r'schema|JSONDecodeError|invalid json|role.*mismatch|facts differ|evidence.*mismatch|output contract|evidence contract', re.I)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def duration(value):
    for key, divisor in [('duration_seconds', 1), ('wall_ms', 1000)]:
        if number(value.get(key)) is not None:
            return value[key] / divisor
    a, b = number(value.get('started_at')), number(value.get('finished_at'))
    return b-a if a is not None and b is not None and b >= a else None


def call_stats(value, parent):
    agents = value.get('agents', value.get('agent_instances', value.get('agent_runtime')))
    calls = value.get('calls')
    source = 'unrecorded'
    if isinstance(agents, dict) and agents and all(isinstance(a.get('llm_calls'), list) for a in agents.values()):
        calls = [call for a in agents.values() for call in a['llm_calls']]
        source = 'agent_call_ledger'
    elif isinstance(calls, list):
        source = 'benchmark_call_ledger'
    if source == 'unrecorded':
        return dict(model_calls_actual=None, model_calls_observed=value.get('model_calls_observed'),
                    model_count_source=source, retries=None, schema_errors=None,
                    schema_errors_observed=None)
    validation_complete = all(call.get('validation_status') in ('VALID', 'REJECTED') for call in calls)
    schema_count = sum(call.get('validation_status') == 'REJECTED' and
                       bool(SCHEMA.search(str(call.get('validation_error', '')))) for call in calls)
    # One completed call per task is the baseline; excess attempts in that task are retries.
    retries = None
    if source == 'agent_call_ledger' and all(call.get('task_id') is not None for call in calls):
        tasks = {}
        for agent, obj in agents.items():
            for call in obj['llm_calls']:
                key = (agent, call['task_id'])
                tasks[key] = tasks.get(key, 0) + 1
        retries = sum(max(0, count-1) for count in tasks.values())
    elif str(parent.get('retry_policy', '')).startswith('none'):
        retries = 0
    return dict(model_calls_actual=len(calls), model_calls_observed=value.get('model_calls_observed'),
                model_count_source=source, retries=retries,
                schema_errors=schema_count if validation_complete else None,
                schema_errors_observed=sum(bool(SCHEMA.search(str(c.get('error', '')))) or
                                           (c.get('validation_status') == 'REJECTED' and
                                            bool(SCHEMA.search(str(c.get('validation_error', ''))))) for c in calls))


def row_for(path, sha, value, parent, sample, phase, mode, scope):
    identity = value.get('kernel_identity', parent.get('kernel_identity', {}))
    kernel_hash = identity.get('code_sha256') if isinstance(identity, dict) else None
    version = value.get('code_version', parent.get('code_version'))
    # Only explicit full-code identity is admitted to verified same-version groups.
    verified_version = isinstance(version, dict) and bool(version.get('source_hashes'))
    version_key = digest(json.dumps(version, sort_keys=True).encode()) if verified_version else 'UNRECORDED:' + sha
    status = value.get('status')
    if status is None and isinstance(value.get('success'), bool):
        status = 'passed' if value['success'] else 'failed'
    passed = status in ('passed', 'success', 'SUCCEEDED')
    errors = [str(value['error'])] if value.get('error') else []
    errors += [str(e.get('error', 'unknown task failure')) for e in value.get('events', []) if e.get('event') == 'FAILED']
    errors += [str(c['error']) for c in value.get('calls', []) if c.get('error')]
    if value.get('label_scores'):
        failed_labels = [name for name, correct in value['label_scores'].items() if correct is not True]
        if failed_labels:
            errors.append('label mismatch: ' + ','.join(failed_labels))
    stats = call_stats(value, parent)
    event_schema_errors = sum(bool(SCHEMA.search(e)) for e in errors)
    stats['schema_errors_observed'] = max(stats['schema_errors_observed'] or 0, event_schema_errors)
    started = number(value.get('started_at'))
    if started is None:
        times = [number(c.get('entered_at')) for c in value.get('calls', [])]
        started = min((t for t in times if t is not None), default=None)
    # Parent timestamps identify the batch date only, never a fabricated sample timestamp.
    date_origin = 'sample' if started is not None else 'batch' if number(parent.get('started_at')) is not None else 'unrecorded'
    date_value = started if started is not None else number(parent.get('started_at'))
    baseline = 7 if scope in ('live_workflow', 'fixture_workflow', 'fixture_dag_benchmark') else parent.get('workers')
    if scope == 'model_matrix':
        baseline = 4
    if phase == 'warmup_call':
        baseline = 1
    return dict(run_id=path.stem + sample, source_path=str(path), source_sha256=sha,
                sample=sample or '/', scope=scope, phase=phase, mode=str(mode),
                date=datetime.fromtimestamp(date_value, timezone(timedelta(hours=8))).isoformat() if date_value is not None else None,
                date_origin=date_origin, kernel_hash=kernel_hash, code_version=version_key,
                code_version_verified=verified_version, case_id=parent.get('case_id', value.get('case_id')),
                num_parallel=parent.get('num_parallel', parent.get('num_parallel_declared')),
                output_token_cap=parent.get('output_token_cap', parent.get('max_new_tokens')),
                status=status or 'unknown', passed=passed, duration_seconds=duration(value),
                started_at=value.get('started_at'), finished_at=value.get('finished_at'),
                task_states=value.get('states', {}), failure_reasons=errors,
                model_calls_baseline=baseline, **stats)


def flatten(path, sha, data):
    name = path.name
    scope = ('live_workflow' if name.startswith('live-workflow-') else
             'fixture_workflow' if name.startswith('fixture-workflow-') else
             'fixture_dag_benchmark' if name.startswith('fixture-eval-') else
             'model_matrix' if name.startswith('matrix-') else 'model_microbenchmark')
    if 'pairs' not in data:
        yield row_for(path, sha, data, data, '', 'measurement', data.get('workers', 'unrecorded'), scope)
        return
    warmup = data.get('warmup', {})
    if isinstance(warmup, list):
        # Legacy warmup lists contain individually timed calls, not timed workflow batches.
        for i, call in enumerate(warmup):
            value = dict(call, calls=[call])
            if number(call.get('elapsed_ms')) is not None:
                value['duration_seconds'] = call['elapsed_ms']/1000
            yield row_for(path, sha, value, data, f'/warmup/{i}', 'warmup_call', 'single_call', scope)
    elif isinstance(warmup, dict):
        for mode, value in warmup.items():
            yield row_for(path, sha, value, data, f'/warmup/{mode}', 'warmup_batch', mode, scope)
    for index, pair in enumerate(data.get('pairs', [])):
        for mode in ('serial', 'parallel', '1', '4'):
            if mode in pair:
                yield row_for(path, sha, pair[mode], data, f'/pairs/{index}/{mode}', 'measurement', mode, scope)


def groups(rows):
    buckets = {}
    for row in rows:
        key = tuple(row.get(k) for k in ('code_version', 'scope', 'case_id', 'phase', 'mode', 'num_parallel', 'output_token_cap'))
        buckets.setdefault(key, []).append(row)
    result = []
    for key, samples in buckets.items():
        times = sorted(r['duration_seconds'] for r in samples if r['duration_seconds'] is not None)
        result.append(dict(code_version=key[0], code_version_verified=samples[0]['code_version_verified'],
                           scope=key[1], case_id=key[2], phase=key[3], mode=key[4], num_parallel=key[5], output_token_cap=key[6],
                           attempts=len(samples), passed=sum(r['passed'] for r in samples),
                           pass_rate=sum(r['passed'] for r in samples)/len(samples),
                           timed_samples=len(times), missing_timings=len(samples)-len(times),
                           median_seconds=statistics.median(times) if times else None,
                           p90_seconds=times[math.ceil(.9*len(times))-1] if times else None,
                           retries_recorded=sum(r['retries'] for r in samples if r['retries'] is not None),
                           retries_unknown_samples=sum(r['retries'] is None for r in samples),
                           schema_errors_recorded=sum(r['schema_errors'] for r in samples if r['schema_errors'] is not None),
                           schema_errors_unknown_samples=sum(r['schema_errors'] is None for r in samples),
                           run_ids=[r['run_id'] for r in samples]))
    return result


def md(value):
    return ('未记录' if value is None else json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list))
            else str(value)).replace('|', '\\|').replace('\n', ' ')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-root', action='append', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--kernel-events', type=Path, help='Optional read-only trace; counts are observed lower bounds')
    args = parser.parse_args()
    paths = sorted({p.resolve() for root in args.input_root for pattern in PATTERNS for p in root.rglob(pattern)})
    if not paths:
        parser.error('No matching evidence files')
    output = args.output_dir.resolve()
    if any(output == root.resolve() or output in root.resolve().parents or root.resolve() in output.parents for root in args.input_root):
        parser.error('Output directory must be outside each input root')
    output.mkdir(parents=True, exist_ok=False)
    rows, sources = [], []
    for path in paths:
        content = path.read_bytes()
        sha = digest(content)
        source = dict(path=str(path), sha256=sha, bytes=len(content))
        try:
            data = json.loads(content)
            if not isinstance(data, dict):
                raise ValueError('top-level JSON must be an object')
            extracted = list(flatten(path, sha, data))
            if not extracted:
                raise ValueError('no run samples in artifact')
            rows.extend(extracted)
            source['samples'] = len(extracted)
        except (ValueError, TypeError, KeyError) as exc:
            source['parse_error'] = str(exc)
            row = row_for(path, sha, {'status': 'parse_error', 'error': str(exc)}, {}, '', 'unreadable', 'unknown', 'parse_error')
            rows.append(row)
        sources.append(source)
    if args.kernel_events:
        trace_path = args.kernel_events.resolve()
        content = trace_path.read_bytes()
        events = []
        malformed_lines = 0
        for line in content.decode('utf-8-sig').splitlines():
            if not line.strip():
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                malformed_lines += 1
        sources.append(dict(path=str(trace_path), sha256=digest(content), bytes=len(content),
                            kind='kernel_trace', malformed_lines=malformed_lines))
        for row in rows:
            start, end = number(row['started_at']), number(row['finished_at'])
            prefix = 'linux_' if row['scope'] == 'live_workflow' else 'fixture_' if row['scope'].startswith('fixture') else None
            if row['model_calls_observed'] is None and start is not None and end is not None and prefix:
                row['model_calls_observed'] = sum(e.get('event') == 'enter' and
                    isinstance(e.get('time'), (int, float)) and start <= e['time'] <= end and
                    str(e.get('agent', '')).startswith(prefix) for e in events)
                if row['model_count_source'] == 'unrecorded':
                    row['model_count_source'] = 'time-window trace observation; not an exact ledger'
    changed = [s['path'] for s in sources if digest(Path(s['path']).read_bytes()) != s['sha256']]
    if changed:
        raise RuntimeError('Evidence changed during aggregation: ' + str(changed))
    summary = groups(rows)
    payload = dict(schema_version=1, generated_at=datetime.now(timezone.utc).isoformat(),
                   policy={'unknown': 'null; never filled with zero', 'p90': 'nearest rank ceil(0.9*n)',
                           'timing': 'all recorded attempts including failures; missing timings counted separately',
                           'version': 'verified only with captured code_version.source_hashes; otherwise artifact-local unverified cohort',
                           'warmup': 'retained as separate phases, never pooled with measurements',
                           'schema': 'exact only with complete per-call validation ledger; observed errors are lower bounds'},
                   sources=sources, rows=rows, groups=summary, source_integrity_verified=True)
    (output/'aggregate.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    with (output/'runs.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in r.items()} for r in rows)
    columns = ['run_id', 'date', 'kernel_hash', 'status', 'duration_seconds', 'task_states', 'failure_reasons',
               'model_calls_baseline', 'model_calls_actual', 'model_calls_observed', 'retries', 'schema_errors', 'schema_errors_observed']
    lines = ['# 原始运行汇总', '', '来源、计数口径及完整字段见 aggregate.json；空值表示未记录。', '',
             '| ' + ' | '.join(columns) + ' |', '|' + '|'.join('---' for _ in columns) + '|']
    lines += ['| ' + ' | '.join(md(row.get(c)) for c in columns) + ' |' for row in rows]
    lines += ['', '## 版本与协议分组', '', '旧记录没有工作流版本哈希，UNRECORDED 分组只在同一原始文件内汇总，不能声称同代码版本。', '']
    cols = ['code_version', 'scope', 'phase', 'mode', 'attempts', 'passed', 'pass_rate', 'timed_samples', 'median_seconds', 'p90_seconds', 'retries_unknown_samples', 'schema_errors_unknown_samples']
    lines += ['| ' + ' | '.join(cols) + ' |', '|' + '|'.join('---' for _ in cols) + '|']
    lines += ['| ' + ' | '.join(md(row.get(c)) for c in cols) + ' |' for row in summary]
    (output/'aggregate.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(json.dumps(dict(output=str(output), source_files=len(sources), rows=len(rows),
                          failed_or_unknown=sum(not r['passed'] for r in rows), groups=len(summary),
                          verified_version_rows=sum(r['code_version_verified'] for r in rows),
                          source_integrity_verified=True), ensure_ascii=False))


if __name__ == '__main__':
    main()
