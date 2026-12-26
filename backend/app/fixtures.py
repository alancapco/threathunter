"""Deterministic labelled fixtures. A matches, B does not, C matches benign export."""
from datetime import datetime,timedelta,timezone
from uuid import uuid5,NAMESPACE_URL

def fixture(fixture_id,run_id,seed=17):
    base=datetime(2026,12,20,12,0,tzinfo=timezone.utc)
    source=f'replay:{fixture_id}:{run_id}'
    provenance={'kind':'synthetic_replay','scenario_id':fixture_id,'run_id':str(run_id),'fixture_version':'1.0'}
    records=[]
    def add(key,seconds,event_type,**kwargs):
        records.append({'source':source,'source_event_id':key,'event_time':(base+timedelta(seconds=seconds)).isoformat(),'event_type':event_type,'schema_version':'1.0','parser_version':'fixture@1.0','provenance':provenance,'principal':{'type':'account','external_id':'analyst','display_name':'Lab Analyst'},'application':{'external_id':'lab-files'},'payload':{'synthetic':True,'seed':seed},**kwargs})
    for i in range(5): add(f'failure-{i}',i*10,'auth.login',outcome='failure')
    add('success',50,'auth.login',outcome='success',session={'external_id':'session-1'})
    for i in range(20 if fixture_id!='B' else 19):
        add(f'read-{i}',51+i*2,'file.read',session={'external_id':'session-1'},object={'type':'file','external_id':f'test-file-{i}'},outcome='success')
    if fixture_id=='C':
        add('authorization',45,'export.authorized',session={'external_id':'session-1'},payload={'synthetic':True,'authorization_ref':'LAB-APPROVED-EXPORT','purpose':'Authorized teaching export; investigate before response'})
    # Pad to exactly 1000 events; distinct principal/session prevents false matches.
    for i in range(1000-len(records)):
        add(f'background-{i}',400+i,'auth.login',principal={'type':'account','external_id':f'background-{i}','display_name':'Lab Analyst'},outcome='success',session={'external_id':f'background-session-{i}'})
    return records,{'fixture_id':fixture_id,'fixture_version':'1.0','source':source,'generated':1000,'expected_alerts':0 if fixture_id=='B' else 1,'provenance':provenance,'automatic_containment':False,'expected_rule':'repeated-login-session-reads@1'}
