"""Versioned deterministic rule. Teaching correlation, never automatic containment."""
from datetime import timedelta
from psycopg.types.json import Jsonb
from .repository import normalize

RULE_ID='repeated-login-session-reads';RULE_VERSION='1'

def materialize(c,event):
    original=event['original'] or {};ids={}
    for field,typ in [('principal','account'),('session','session'),('application','application'),('object','file')]:
        value=original.get(field)
        if not value:continue
        entity_type=value.get('type',typ)
        row=c.execute('''INSERT INTO soc.entities(source,entity_type,external_id,display_name) VALUES (%s,%s,%s,%s)
          ON CONFLICT(source,entity_type,external_id) DO UPDATE SET display_name=COALESCE(EXCLUDED.display_name,soc.entities.display_name) RETURNING entity_id''',(event['source'],entity_type,value['external_id'],value.get('display_name'))).fetchone()
        ids[field]=row['entity_id']
    for left,right,kind in [('principal','session','uses_session'),('session','application','accesses_application'),('session','object','reads')]:
        if left not in ids or right not in ids:continue
        if kind=='reads' and event['event_type']!='file.read':continue
        key=f"{ids[left]}:{ids[right]}:{kind}"
        rel=c.execute('''INSERT INTO soc.relations(source_entity,target_entity,relation_type,assertion_type,first_seen,last_seen,logical_key)
        VALUES (%s,%s,%s,'observed',%s,%s,%s) ON CONFLICT(logical_key) DO UPDATE SET first_seen=LEAST(soc.relations.first_seen,EXCLUDED.first_seen),last_seen=GREATEST(soc.relations.last_seen,EXCLUDED.last_seen) RETURNING relation_id''',(ids[left],ids[right],kind,event['event_time'],event['event_time'],key)).fetchone()
        c.execute('INSERT INTO soc.relation_evidence(relation_id,event_time,event_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',(rel['relation_id'],event['event_time'],event['event_id']))

def evaluate(c,event):
    source=event['source'];principal=event['principal_id']
    if not principal and event['session_id']:
        found=c.execute("SELECT principal_id FROM soc.events WHERE source=%s AND session_id=%s AND event_type='auth.login' AND outcome='success' ORDER BY event_time LIMIT 1",(source,event['session_id'])).fetchone()
        principal=found['principal_id'] if found else None
    if not principal:return
    # Serialize each source-scoped principal: independent late work items enrich one alert.
    c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,2))',(source+':'+principal,))
    successes=c.execute("SELECT * FROM soc.events WHERE source=%s AND principal_id=%s AND event_type='auth.login' AND outcome='success' AND session_id IS NOT NULL AND event_time BETWEEN %s AND %s ORDER BY event_time,event_id",(source,principal,event['event_time']-timedelta(minutes=5),event['event_time']+timedelta(minutes=5))).fetchall()
    for success in successes:
        s=success['event_time']
        failures=c.execute("SELECT * FROM soc.events WHERE source=%s AND principal_id=%s AND event_type='auth.login' AND outcome='failure' AND event_time >= %s AND event_time < %s ORDER BY event_time DESC,event_id",(source,principal,s-timedelta(minutes=5),s)).fetchall()
        if len(failures)<5:continue
        # Latest 5 preceding failures maximize the valid strictly later read interval.
        anchor=failures[4]['event_time'];deadline=anchor+timedelta(minutes=5)
        reads=c.execute("SELECT * FROM soc.events WHERE source=%s AND session_id=%s AND event_type='file.read' AND event_time > %s AND event_time <= %s AND event_time < %s ORDER BY event_time,event_id",(source,success['session_id'],s,deadline,s+timedelta(minutes=5))).fetchall()
        if len(reads)<20:continue
        selected_failures=[f for f in failures if f['event_time']>=reads[-1]['event_time']-timedelta(minutes=5)]
        authorizations=c.execute("SELECT * FROM soc.events WHERE source=%s AND principal_id=%s AND event_type='export.authorized' AND session_id=%s AND event_time >= %s AND event_time <= %s ORDER BY event_time,event_id",(source,principal,success['session_id'],anchor,reads[-1]['event_time'])).fetchall()
        matched=selected_failures+[success]+reads+authorizations
        reason={'failure_count':len(selected_failures),'read_count':len(reads),'window_start':str(min(x['event_time'] for x in matched)),'window_end':str(max(x['event_time'] for x in matched)),'configuration_revision':'teaching-defaults@1','failure_threshold':5,'read_threshold':20,'combined_window_seconds':300,'benign_context':[x['payload'] for x in authorizations],'automatic_containment':False,'interpretation':'Correlation requiring analyst investigation, not proof of compromise'}
        row=c.execute('''INSERT INTO soc.alerts(source,rule_id,rule_version,successful_login_event_time,successful_login_event_id,reason,provenance)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(rule_id,rule_version,source,successful_login_event_id)
        DO UPDATE SET reason=EXCLUDED.reason,updated_at=now() RETURNING alert_id,(xmax=0) AS created''',(source,RULE_ID,RULE_VERSION,s,success['event_id'],Jsonb(reason),Jsonb(success['provenance']))).fetchone()
        aid=row['alert_id']
        for evidence in matched:
            c.execute('INSERT INTO soc.alert_evidence(alert_id,event_time,event_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',(aid,evidence['event_time'],evidence['event_id']))
        if row['created']:
            c.execute("INSERT INTO soc.outbox(event_type,payload,logical_key,state,last_error) VALUES ('alert.created',%s,%s,'blocked','integration_not_configured') ON CONFLICT DO NOTHING",(Jsonb({'alert_id':str(aid),'source':source,'provenance':success['provenance']}),'alert:'+str(aid)))
            c.execute('INSERT INTO soc.tracecat_deliveries(alert_id,external_key) VALUES (%s,%s) ON CONFLICT DO NOTHING',(aid,'th:'+str(aid)))
            c.execute("INSERT INTO soc.audit(event_name,caller,source,detail) VALUES ('alert.created','detector',%s,%s)",(source,Jsonb({'alert_id':str(aid),'rule':RULE_ID+'@'+RULE_VERSION})))
