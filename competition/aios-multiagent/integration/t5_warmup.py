"""One recorded, excluded-from-metrics model warmup through the T5 AIOS Kernel."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import uuid
import requests

from cerebrum.llm.apis import LLMQuery
from cerebrum.utils.communication import send_request
from agents import create_agent_team
from probe import checked
from role_access import register_agent_team


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--kernel', required=True)
    p.add_argument('--output', required=True, type=Path)
    a = p.parse_args()
    started = time.time()
    identity = requests.get(a.kernel.rstrip('/') + '/integration/status', timeout=10).json()
    agents = create_agent_team('t5warm')
    register_agent_team(a.kernel.rstrip('/'), agents)
    agent = agents['log']
    query = LLMQuery(llms=[{'name':'qwen2.5:7b','backend':'ollama'}], temperature=0,
        max_new_tokens=32, messages=[{'role':'user','content':'Warmup only. Reply with a short JSON object: {"ready": true}'}],
        action_type='chat_with_json_output', message_return_type='json', response_format={'type':'json_object'})
    text = checked(send_request(agent.agent_id, query, a.kernel.rstrip('/')))
    value = {'run_id':uuid.uuid4().hex,'status':'passed','started_at':started,'finished_at':time.time(),
        'duration_seconds':time.time()-started,'model':'qwen2.5:7b','backend':'Ollama',
        'kernel_sha256':identity.get('code_sha256'),'agent_id':agent.agent_id,'model_calls':1,
        'output_sha256':hashlib.sha256(text.encode()).hexdigest(),'output_chars':len(text),
        'excluded_from_performance_groups':True}
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(value,ensure_ascii=False))


if __name__ == '__main__':
    main()
