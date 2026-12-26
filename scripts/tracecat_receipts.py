#!/usr/bin/env python3
"""Record allowlisted runtime metadata and health only; never dump container env."""
import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import urllib.request
import urllib.error
from tracecat_runtime import DEPLOY, PROJECT, compose


def capture():
    endpoints=[]
    for path in ['/', '/api/health']:
        try:
            with urllib.request.urlopen('http://127.0.0.1:8089'+path, timeout=15) as response:
                endpoints.append({'path':path,'status':response.status,'content_type':response.headers.get('content-type'),'body':response.read(2048).decode() if path!="/" else 'HTML received; omitted'})
        except (urllib.error.HTTPError,urllib.error.URLError) as error:
            endpoints.append({'path':path,'status':getattr(error,'code',None),'error':'UNREACHABLE' if not hasattr(error,'code') else 'HTTP_ERROR'})
    names=subprocess.check_output(['docker','ps','-aq','--filter','label=com.docker.compose.project='+PROJECT],text=True).split()
    containers=json.loads(subprocess.check_output(['docker','inspect']+names,text=True))
    safe=[{'name':c['Name'],'status':c['State']['Status'],'exit_code':c['State']['ExitCode'],'health':c['State'].get('Health',{}).get('Status','not_configured'),'restart_count':c['RestartCount'],'port_bindings':c['HostConfig']['PortBindings'],'image_id':c['Image'],'mounts':[{'type':m['Type'],'destination':m['Destination']} for m in c['Mounts']]} for c in containers]
    stats=subprocess.check_output(['docker','stats','--no-stream','--format','{{json .}}']+names,text=True)
    images={c['Image'] for c in containers}
    image_metadata=json.loads(subprocess.check_output(['docker','image','inspect']+sorted(images),text=True))
    image_safe=[{'id':i['Id'],'architecture':i['Architecture'],'size':i['Size'],'repo_digests':i['RepoDigests']} for i in image_metadata]
    versions={
        'application':subprocess.check_output(['docker','exec',PROJECT+'-postgres_db','psql','-U','postgres','-d','postgres','-At','-c','SELECT version(); SELECT extname,extversion FROM pg_extension;'],text=True).splitlines(),
        'temporal':subprocess.check_output(['docker','exec',PROJECT+'-temporal_postgres_db','psql','-U','temporal','-d','postgres','-At','-c','SELECT version();'],text=True).splitlines(),
    }
    receipt={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'endpoints':endpoints,'containers':safe,'stats':[json.loads(s) for s in stats.splitlines()],'images':image_safe,'database_versions':versions,'g0':'blocked_ui_permissions_and_authorized_signup','g5':'blocked_no_published_workflows','inference_calls_by_this_task':0,'security_scan':'NOT_PERFORMED_NO_VULNERABILITY_FREE_CLAIM'}
    (DEPLOY/'receipts/runtime-health.json').write_text(json.dumps(receipt,indent=2)+'\n')
    hashes={str(p.relative_to(DEPLOY/'upstream')):hashlib.sha256(p.read_bytes()).hexdigest() for p in (DEPLOY/'upstream').rglob('*') if p.is_file()}
    (DEPLOY/'receipts/all-upstream-checksums.json').write_text(json.dumps(hashes,indent=2)+'\n')
    print(json.dumps({'checked_at':receipt['checked_at'],'endpoints':endpoints,'running':sum(c['status']=='running' for c in safe),'successful_one_shots':sum(c['status']=='exited' and c['exit_code']==0 for c in safe),'restart_count':sum(c['restart_count'] for c in safe),'image_bytes':sum(i['size'] for i in image_safe),'all_arm64':all(i['architecture']=='arm64' for i in image_safe)},indent=2))

if __name__=='__main__': capture()
