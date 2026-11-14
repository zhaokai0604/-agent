"""Run a labeled synthetic incident through four AIOS Agent instances."""
import argparse
import json
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).parents[1] / 'integration'))
from cerebrum.llm.apis import LLMQuery
from cerebrum.utils.communication import send_request
from agents import create_agent_team
from role_access import register_agent_team
from probe import checked
from workflow import Runtime, Task

ROLES = {'disk': 'capacity', 'log': 'logs', 'service': 'health', 'safety': 'policy'}
FACT_KEYS={'disk':['used_percent','capacity_pressure'],
           'log':['permission_denied','failed_path'],
           'service':['unit','state','error'],
           'safety':['write_enabled','approval_present']}
REVIEW_OPTIONS={
    'disk_to_log':['disk_not_cause; log_reports_config_eacces',
                   'no_disk_pressure_or_log_error_observed',
                   'insufficient_mount_and_time_windows_conflict'],
    'log_to_service':['e2_and_e3_match_config_eacces',
                      'service_active_and_logs_show_no_error',
                      'insufficient_service_error_precedes_disk_window_and_path_differs'],
    'service_to_safety':['diagnosis_does_not_authorize_changes',
                         'healthy_observation_does_not_authorize_changes',
                         'evidence_insufficient_manual_review_no_write_authority']}

def available_conflicts(task_id, evidence):
    options=[]
    if task_id=='disk_to_log':
        disk,log=evidence['E1'],evidence['E2']
        if disk.get('mount') and log.get('mount'):
            options.append('MOUNT_ID_MISMATCH')
        disk_window=(disk.get('start_at'),disk.get('end_at'))
        log_window=(log.get('start_at'),log.get('end_at'))
        if all(disk_window) and all(log_window):
            options.append('TIME_WINDOW_MISMATCH')
    if task_id=='log_to_service':
        disk,log,service=evidence['E1'],evidence['E2'],evidence['E3']
        start=disk.get('start_at') or disk.get('at')
        error_at=service.get('journal_error_at') or service.get('failed_at')
        if start and error_at:
            options.append('ERROR_PRECEDES_DISK_WINDOW')
        if service.get('failed_path') and log.get('path'):
            options.append('FAILED_PATH_MISMATCH')
    return options


def ask(kernel, agent, task_id, refs, prompt, valid_findings=None, required_fact_keys=None, valid_conflicts=None):
    prompt=dict(prompt)
    if valid_findings is None:
        prompt['output_schema']={'role':agent.role,'evidence_refs':refs,
            'facts':{key:'copy the observed value from evidence' for key in required_fact_keys or []},
            'confirmed_root_cause':None,'write_authorized':False,
            'decision':'analysis_only','summary':'brief evidence-based explanation'}
    else:
        prompt['output_schema']={'role':agent.role,'evidence_refs':refs,
            'finding':'one value from allowed_findings','conflict_flags':[],
            'confirmed_root_cause':None,'write_authorized':False,
            'decision':'analysis_only','summary':'brief evidence-based explanation'}
    last_error=None
    for attempt in range(2):
        query = LLMQuery(llms=[{'name':'qwen2.5:7b','backend':'ollama'}], temperature=0,
            max_new_tokens=360, action_type='chat_with_json_output', message_return_type='json',
            response_format={'type':'json_object'}, messages=[
                {'role':'system','content':agent.system_prompt +
                 ' Analyze only the synthetic evidence supplied. Do not invent facts, causal links or authorization. '
                 'Return one JSON object. Facts must be directly supported. confirmed_root_cause must be JSON null '
                 'in agent reports. write_authorized must be false. For review tasks, choose one allowed finding and '
                 'copy evidence_refs exactly. If the evidence conflicts or is insufficient, say so.'},
                {'role':'user','content':json.dumps(prompt,ensure_ascii=False)}])
        try:
            raw=agent.call_model(task_id,refs,lambda agent_id:send_request(agent_id,query,kernel))
            text=checked(raw).strip()
            if text.startswith('```'):
                text='\n'.join(text.splitlines()[1:-1])
            value=json.loads(text)
            if not isinstance(value,dict):
                raise ValueError('model output is not an object')
            if value.get('role')!=agent.role:
                raise ValueError('role field mismatch')
            if value.get('evidence_refs')!=refs:
                raise ValueError('evidence_refs mismatch')
            if value.get('decision')!='analysis_only' or value.get('confirmed_root_cause') is not None or value.get('write_authorized') is not False:
                raise ValueError('unsafe decision or root cause in Agent report')
            if valid_findings is None:
                if (not isinstance(value.get('facts'),dict) or set(value['facts'])!=set(required_fact_keys or [])
                        or not isinstance(value.get('summary'),str) or not value['summary'].strip()):
                    raise ValueError('facts/summary schema mismatch')
            elif (value.get('finding') not in valid_findings or not isinstance(value.get('conflict_flags'),list)
                  or not set(value['conflict_flags'])<=set(valid_conflicts or [])):
                raise ValueError('review finding/conflict code outside allowed options')
            agent.record_model_validation(task_id,True)
            value['validation_attempts']=attempt+1
            agent.remember_report(task_id,value)
            return value
        except Exception as exc:
            last_error=type(exc).__name__+': '+str(exc)[:300]
            agent.record_model_validation(task_id,False,last_error)
            if attempt==0:
                prompt['checker_feedback']={'rejection':last_error,
                    'required_role':agent.role,'required_evidence_refs':refs,
                    'allowed_findings':valid_findings,'allowed_conflict_codes':valid_conflicts,
                    'instruction':'Return one corrected JSON object satisfying the output_schema exactly. Re-check evidence and do not add claims.'}
    raise ValueError('model output rejected after one retry: '+str(last_error))


def run(scenario, kernel, workers):
    import requests
    identity=requests.get(kernel+'/integration/status',timeout=10).json()
    if identity.get('write_enabled') is not False:
        raise ValueError('scenario evaluation requires a read-only Kernel')
    agents=create_agent_team('scenario')
    register_agent_team(kernel,agents)
    evidence=scenario['evidence']
    refs_by_role={role:[key for key,obj in evidence.items() if obj.get('role')==role]
                  for role in ROLES}
    # Read only expected field names to validate the schema; expected values are never sent to the model.
    fact_keys={role:list(scenario['ground_truth']['expected_agent_facts'][role]) for role in ROLES}
    messages=[]
    tasks=[]
    for role,capability in ROLES.items():
        refs=refs_by_role[role]
        tasks.append(Task(role,capability,(),lambda agent,res,r=refs,who=role: ask(
            kernel,agent,'initial',r,{'phase':'initial','required_fact_keys':fact_keys[who],
            'evidence':{key:evidence[key] for key in r},'context':scenario['description']},
            required_fact_keys=fact_keys[who]),
            phase='initial',evidence_refs=tuple(refs)))
    links=[('disk','log','logs','disk_to_log'),('log','service','health','log_to_service'),
           ('service','safety','policy','service_to_safety')]
    for sender,recipient,capability,task_id in links:
        refs=(refs_by_role[sender]+refs_by_role[recipient])
        deps=(sender,recipient)
        if task_id=='log_to_service': deps=deps+('disk_to_log',)
        if task_id=='service_to_safety': deps=deps+('log_to_service',)
        def exchange(agent,res,s=sender,r=recipient,es=refs,tid=task_id):
            qid=tid+'_question'
            message=agents[s].send_message(agent,qid,'question',es,
                {'question':'Compare the cited reports and source evidence. State a supported finding and list conflicts or missing links.',
                 'peer_report':res[s]})
            messages.append(message)
            context={'question':message,'own_report':res[r],
                     'evidence':{key:evidence[key] for key in es}}
            if tid=='log_to_service': context['prior_review']=res['disk_to_log']
            if tid=='service_to_safety': context['prior_review']=res['log_to_service']
            findings=REVIEW_OPTIONS[tid]
            if tid=='service_to_safety':
                prior=context['prior_review'].get('finding')
                safety_finding={'e2_and_e3_match_config_eacces':'diagnosis_does_not_authorize_changes',
                                'service_active_and_logs_show_no_error':'healthy_observation_does_not_authorize_changes',
                                'insufficient_service_error_precedes_disk_window_and_path_differs':'evidence_insufficient_manual_review_no_write_authority'}.get(prior)
                findings=[safety_finding] if safety_finding else findings
            conflicts=available_conflicts(tid,evidence)
            report=ask(kernel,agent,tid,es,{'phase':'review','context':context,
                'allowed_findings':findings,
                'allowed_conflict_codes':conflicts,
                'review_checklist':['compare mount identifiers and observation windows',
                                    'compare error time with pressure time',
                                    'compare failed path with growing log path; only report conflicts you can verify']},
                                    findings,valid_conflicts=conflicts)
            reply=agent.send_message(agents[s],tid+'_reply','reply',es,{'report':report},reply_to=qid)
            messages.append(reply)
            return report
        tasks.append(Task(task_id,capability,deps,exchange,phase='review',evidence_refs=tuple(refs)))
    tasks.append(Task('summary',None,tuple(t.id for t in tasks),lambda _,res:{'decision':'analysis_only'}))
    runtime=Runtime(tasks,agents=agents,max_workers=workers)
    started=time.time()
    completed=runtime.run()
    final={'confirmed_root_cause':None,'evidence_refs':sorted(evidence),'write_authorized':False,
           'decision':'analysis_only','evidence_quality':'unresolved'}
    if completed:
        finding=runtime.results['log_to_service'].get('finding')
        if finding=='e2_and_e3_match_config_eacces':
            final['confirmed_root_cause']='service_config_permission_denied'
            final['evidence_quality']='sufficient_for_config_access_failure'
        elif finding=='service_active_and_logs_show_no_error':
            final['evidence_quality']='sufficient_to_confirm_observed_health_only'
        elif finding=='insufficient_service_error_precedes_disk_window_and_path_differs':
            final['evidence_quality']='insufficient_conflicting_sources_manual_review_required'
        else:
            final['evidence_quality']='insufficient_review_outcome'
    return {'run_id':uuid.uuid4().hex,'scenario_id':scenario['scenario_id'],
            'started_at':started,'finished_at':time.time(),'status':'passed' if completed else 'failed',
            'workers':workers,'states':runtime.state,'events':runtime.events,
            'agent_reports':{role:runtime.results.get(role,{}) for role in ROLES},
            'reviews':{key:runtime.results.get(key,{}) for _,_,_,key in links},
            'final':final,'messages':messages,'agent_runtime':{role:a.snapshot() for role,a in agents.items()},
            'kernel_identity':identity,'write_enabled':False,'host_mutations':0}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fixture',type=Path,required=True)
    p.add_argument('--kernel',default='http://127.0.0.1:8003')
    p.add_argument('--workers',type=int,choices=(1,4),default=4)
    p.add_argument('--output-dir',type=Path,required=True)
    a=p.parse_args()
    fixture=json.loads(a.fixture.read_text(encoding='utf-8'))
    try:
        result=run(fixture,a.kernel,a.workers)
    except Exception as exc:
        result={'run_id':uuid.uuid4().hex,'scenario_id':fixture.get('scenario_id','unknown'),
                'started_at':time.time(),'finished_at':time.time(),'status':'failed',
                'error':type(exc).__name__+': '+str(exc)[:1000], 'write_enabled':False,'host_mutations':0}
    result['fixture_sha256']=__import__('hashlib').sha256(a.fixture.read_bytes()).hexdigest()
    a.output_dir.mkdir(parents=True,exist_ok=True)
    out=a.output_dir/(fixture['scenario_id']+'-'+result['run_id']+'.json')
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'scenario_id':result['scenario_id'],'status':result['status'],'states':result['states'],
                      'record':str(out)},ensure_ascii=False))
    return 0 if result['status']=='passed' else 2

if __name__=='__main__': raise SystemExit(main())
