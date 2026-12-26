#!/usr/bin/env python3
"""Isolated Tracecat 1.6.0 lab operator; never reads the root SOC .env.

Review before execution. prepare creates secrets once; lock resolves public image
manifests; check prints only an allowlisted non-secret summary. No reset/delete.
"""
from __future__ import annotations
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / 'deploy/tracecat'
UPSTREAM = DEPLOY / 'upstream/1.6.0'
COMMIT = '6c9d641963d21a4b32aaeeb6518822463639acd1'
PROJECT = 'threathunter-tracecat'
SERVICES = ['caddy','api','ui','worker','background-worker','executor','agent-worker','agent-executor','litellm','mcp','postgres_db','temporal_postgres_db','temporal','temporal_ui','minio','redis','migrations','minio-init']

def compose(*args: str, capture=True):
    cmd = ['docker','compose','--project-name',PROJECT,'--project-directory',str(UPSTREAM),'--env-file',str(DEPLOY/'.env'),'-f',str(UPSTREAM/'docker-compose.yml'),'-f',str(DEPLOY/'compose.override.yaml')]
    if (DEPLOY/'compose.images.json').exists():
        cmd += ['-f',str(DEPLOY/'compose.images.json')]
    return subprocess.run(cmd+list(args),capture_output=capture,text=True,check=True)

def prepare():
    env = DEPLOY/'.env'
    if env.exists():
        raise SystemExit('Refusing to replace existing Tracecat secrets.')
    local = DEPLOY/'local-registry'
    local.mkdir(exist_ok=True)
    values = {
        'COMPOSE_PROJECT_NAME': PROJECT, 'PUBLIC_APP_PORT':'8089',
        'PUBLIC_APP_URL':'http://127.0.0.1:8089',
        'TRACECAT__ALLOW_ORIGINS':'http://127.0.0.1:8089',
        'TRACECAT__AUTH_SUPERADMIN_EMAIL':'operator@threathunter.local',
        'TRACECAT__DB_ENCRYPTION_KEY':base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        'TRACECAT__SERVICE_KEY':secrets.token_hex(32),
        'TRACECAT__SIGNING_SECRET':secrets.token_hex(32),
        'USER_AUTH_SECRET':secrets.token_hex(32),
        'TRACECAT__POSTGRES_PASSWORD':secrets.token_hex(32),
        'TEMPORAL__POSTGRES_PASSWORD':secrets.token_hex(32),
        'MINIO_ROOT_PASSWORD':secrets.token_hex(32),
        'TRACECAT__LOCAL_REPOSITORY_PATH':str(local),
        'TEMPORAL__THREADPOOL_MAX_WORKERS':'8',
        'TEMPORAL__MAX_CONCURRENT_ACTIVITIES':'8',
        'TEMPORAL__MAX_CONCURRENT_WORKFLOW_TASKS':'8',
        'TRACECAT__EXECUTOR_MAX_CONCURRENT_ACTIVITIES':'4',
        'TRACECAT__EXECUTOR_THREADPOOL_MAX_WORKERS':'4',
        'TRACECAT__AGENT_MAX_CONCURRENT_ACTIVITIES':'2',
        'TRACECAT__AGENT_EXECUTOR_MAX_CONCURRENT_ACTIVITIES':'1',
    }
    lines = []
    for line in (UPSTREAM/'env.example').read_text().splitlines():
        key = line.split('=',1)[0]
        lines.append(key+'='+values.pop(key) if key in values else line)
    lines += [key+'='+value for key,value in values.items()]
    lines += ['TRACECAT__IMAGE_TAG=1.6.0','TRACECAT__DB_AUTH_POOL_SIZE=2','TRACECAT__DB_AUTH_MAX_OVERFLOW=2']
    fd = os.open(env,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as output:
        output.write('\n'.join(lines)+'\n')
    override = ['services:']
    for service in SERVICES:
        override += [f'  {service}:',f'    container_name: {PROJECT}-{service}']
        if service == 'caddy':
            override += ['    ports: !override', '      - "127.0.0.1:8089:8089"']
    (DEPLOY/'compose.override.yaml').write_text('\n'.join(override)+'\n')
    checksums = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in UPSTREAM.iterdir() if p.is_file()}
    (DEPLOY/'receipts/upstream-checksums.json').write_text(json.dumps({'commit':COMMIT,'sha256':checksums},indent=2)+'\n')
    print('Created separate mode-0600 Tracecat env and isolated override; no secrets displayed.')

def config():
    return json.loads(compose('config','--format','json').stdout)

def lock():
    data = config()
    images = sorted({service['image'] for service in data['services'].values()})
    def inspect(image):
        result = subprocess.run(['docker','buildx','imagetools','inspect',image],capture_output=True,text=True,check=True).stdout
        digest = re.search(r'^Digest:\s+(sha256:[a-f0-9]{64})', result,re.M).group(1)
        if 'linux/arm64' not in result:
            raise RuntimeError('ARM64 manifest missing for '+image)
        return image, {'digest':digest,'manifest':result,'arm64':True}
    manifests = dict(ThreadPoolExecutor(max_workers=5).map(inspect,images))
    override = {'services':{name:{'image':service['image'].split('@')[0]+'@'+manifests[service['image']]['digest'],'platform':'linux/arm64'} for name,service in data['services'].items()}}
    (DEPLOY/'compose.images.json').write_text(json.dumps(override,indent=2)+'\n')
    (DEPLOY/'receipts/image-manifests.json').write_text(json.dumps({'commit':COMMIT,'images':manifests},indent=2)+'\n')
    print(f'Pinned {len(images)} image indexes; all include linux/arm64.')

def check():
    data=config()
    assert len(data['services']) == 18
    ports=[]
    for name,service in data['services'].items():
        for port in service.get('ports',[]):
            assert name == 'caddy' and port['host_ip']=='127.0.0.1' and str(port['published'])=='8089' and port['target']==8089
            ports.append({'service':name,'host_ip':port['host_ip'],'published':port['published'],'target':port['target']})
        assert service.get('container_name','').startswith(PROJECT+'-')
        assert '@sha256:' in service['image']
        for key,value in service.get('environment',{}).items():
            if key.endswith('DB_URI') and value:
                assert '@postgres_db:5432/postgres' in value
    assert len(ports)==1
    assert data['networks']['core-db']['internal'] and data['networks']['temporal-db']['internal']
    summary={'project':PROJECT,'service_count':len(data['services']),'ports':ports,'images':{n:s['image'] for n,s in data['services'].items()},'separate_database':True,'model_credentials_configured':False}
    (DEPLOY/'receipts/config-safe.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps(summary,indent=2))

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=['prepare','lock','check','pull','up','status'])
    operation=parser.parse_args().operation
    if operation=='prepare': prepare()
    elif operation=='lock': lock()
    elif operation=='check': check()
    elif operation=='pull': compose('pull',capture=False)
    elif operation=='up': check(); compose('up','-d','--wait','--wait-timeout','300',capture=False)
    elif operation=='status': print(compose('ps','--format','json').stdout)
