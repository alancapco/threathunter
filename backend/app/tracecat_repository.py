"""Durable remote-effect fencing; no integration simulation or network calls."""
import secrets,uuid
from psycopg.types.json import Jsonb
from .repository import fingerprint,normalize
from .auth import digest

class TracecatRepository:
    def __init__(self,database):self.db=database
    @staticmethod
    def row(c,delivery_id):
        row=c.execute('SELECT * FROM soc.tracecat_deliveries WHERE delivery_id=%s FOR UPDATE',(delivery_id,)).fetchone()
        if not row:raise KeyError('delivery')
        return row
    def claim(self,delivery_id,*,attempt_id,operation,external_key,workflow_id,workflow_revision):
        with self.db.connect() as c:
            row=self.row(c,delivery_id)
            if row['external_key']!=external_key or row['operation']!=operation:raise ValueError('Delivery identity conflict')
            if row.get('workflow_id')!=workflow_id or row.get('workflow_revision')!=workflow_revision:raise ValueError('Workflow is not provisioned for delivery')
            if row['attempt_id'] and str(row['attempt_id'])!=attempt_id:raise ValueError('Claim already bound')
            if row['state'] not in ('dispatching','workflow_started','claimed') or not row['callback_hash']:raise ValueError('Unsafe delivery state')
            c.execute("UPDATE soc.tracecat_deliveries SET attempt_id=%s,claim_owner=%s,state='claimed',updated_at=now() WHERE delivery_id=%s",(attempt_id,workflow_id,delivery_id))
            return {'delivery_id':str(delivery_id),'attempt_id':attempt_id,'state':'claimed'}
    def issue_create_permit(self,delivery_id,*,attempt_id,external_key,lookup_complete,matches):
        with self.db.connect() as c:
            row=self.row(c,delivery_id)
            if row['external_key']!=external_key or str(row['attempt_id'])!=attempt_id or row['operation']!='ensure':raise ValueError('Permit identity conflict')
            if row['create_permit_id'] is not None:raise ValueError('Create permit permanently consumed; reconcile required')
            if not lookup_complete or matches or row['state']!='claimed':raise ValueError('Complete zero-match lookup required')
            permit=uuid.uuid4()
            c.execute("UPDATE soc.tracecat_deliveries SET create_permit_id=%s,create_permit_consumed_at=now(),state='create_authorized',updated_at=now() WHERE delivery_id=%s",(permit,delivery_id))
            return {'permit_id':str(permit),'external_key':external_key,'attempt_id':attempt_id}
    def record_receipt(self,receipt,*,capability):
        fp=fingerprint(receipt)
        with self.db.connect() as c:
            row=self.row(c,receipt['delivery_id'])
            if not row['callback_hash'] or not secrets.compare_digest(digest(capability),row['callback_hash']):raise PermissionError('Wrong callback capability')
            previous=c.execute('SELECT * FROM soc.tracecat_receipts WHERE receipt_id=%s',(receipt['receipt_id'],)).fetchone()
            if previous:
                if previous['fingerprint']!=fp:raise ValueError('Receipt replay conflict')
                return previous['receipt']
            for field in ('external_key','operation','message_id','attempt_id','workflow_id','workflow_revision'):
                if str(row.get(field))!=str(receipt.get(field)):raise ValueError('Receipt identity mismatch')
            case=receipt.get('case');result=receipt['result']
            if row['state'] in ('linked','conflict','quarantined'):raise ValueError('Finalized delivery cannot be mutated')
            if result=='created' and not row['create_permit_id']:raise ValueError('Created receipt requires consumed permit')
            from datetime import datetime
            if row['observed_at'] and datetime.fromisoformat(receipt['observed_at'].replace('Z','+00:00'))<=row['observed_at']:raise ValueError('Stale receipt')
            if case:
                marker=case.get('payload_marker',{})
                alert=c.execute('SELECT provenance FROM soc.alerts WHERE alert_id=%s',(row['alert_id'],)).fetchone()
                expected={'contract_version':'1.0','external_key':row['external_key'],'alert_id':str(row['alert_id']),'run_id':str(alert['provenance']['run_id']),'provenance_kind':alert['provenance']['kind']}
                if any(str(marker.get(k))!=str(v) for k,v in expected.items()):raise ValueError('Case marker mismatch')
                if row['case_id'] and row['case_id']!=case['id']:
                    c.execute("UPDATE soc.tracecat_deliveries SET state='quarantined',reason='case_identity_conflict' WHERE delivery_id=%s",(row['delivery_id'],))
                    # Persist quarantine before returning a safe conflict result.
                    return {'result':'conflict','state':'quarantined'}
                existing=c.execute('SELECT delivery_id FROM soc.tracecat_deliveries WHERE case_id=%s AND delivery_id<>%s',(case['id'],row['delivery_id'])).fetchone()
                if existing:
                    c.execute("UPDATE soc.tracecat_deliveries SET state='quarantined',reason='case_mapping_conflict' WHERE delivery_id=%s",(row['delivery_id'],))
                    return {'result':'conflict','state':'quarantined'}
            c.execute('INSERT INTO soc.tracecat_receipts(receipt_id,delivery_id,fingerprint,receipt) VALUES (%s,%s,%s,%s)',(receipt['receipt_id'],row['delivery_id'],fp,Jsonb(normalize(receipt))))
            if case and result in ('created','found','refreshed'):
                c.execute("UPDATE soc.tracecat_deliveries SET case_id=%s,projection=%s,observed_at=%s,state='linked',reason='',updated_at=now() WHERE delivery_id=%s",(case['id'],Jsonb(case),receipt['observed_at'],row['delivery_id']))
            elif result in ('conflict','failed'):
                c.execute('UPDATE soc.tracecat_deliveries SET state=%s,reason=%s,updated_at=now() WHERE delivery_id=%s',(result,receipt.get('error_code','workflow_reported_failure'),row['delivery_id']))
            return normalize(receipt)
    def prepare_dispatch(self,delivery_id):
        with self.db.connect() as c:
            row=self.row(c,delivery_id)
            if row['state']!='pending' or not row.get('workflow_id') or not row.get('workflow_revision'):raise ValueError('Delivery not safely provisioned')
            if row.get('dispatch_started_at'):raise ValueError('Previously dispatched; reconcile before retry')
            capability=secrets.token_urlsafe(36)
            c.execute("UPDATE soc.tracecat_deliveries SET state='dispatching',dispatch_started_at=now(),callback_hash=%s,updated_at=now() WHERE delivery_id=%s",(digest(capability),delivery_id))
            alert=c.execute('SELECT * FROM soc.alerts WHERE alert_id=%s',(row['alert_id'],)).fetchone()
            refs=c.execute('SELECT event_time,event_id FROM soc.alert_evidence WHERE alert_id=%s ORDER BY event_time,event_id LIMIT 100',(row['alert_id'],)).fetchall()
            p=alert['provenance']
            return normalize({'contract_version':'1.0','operation':row['operation'],'message_id':row['message_id'],'delivery_id':row['delivery_id'],'alert_id':row['alert_id'],'external_key':row['external_key'],'callback_capability':capability,'scenario_id':p['scenario_id'],'run_id':p['run_id'],'provenance_kind':p['kind'],'rule':{'id':alert['rule_id'],'version':alert['rule_version']},'summary':('[SANDBOX]' if p['kind']=='sandbox_observed' else '[SYNTHETIC]')+' Repeated login and session reads require investigation','evidence_refs':refs,'known_case_id':row['case_id']})
    def finish_dispatch(self,delivery_id,*,state,workflow_execution_id=None,error_code=None):
        if state not in ('workflow_started','outcome_unknown','blocked','dead_letter'):raise ValueError('Unsafe dispatch state')
        with self.db.connect() as c:
            row=self.row(c,delivery_id)
            if row['state'] in ('linked','claimed','create_authorized'):
                c.execute('UPDATE soc.tracecat_deliveries SET workflow_execution_id=COALESCE(workflow_execution_id,%s) WHERE delivery_id=%s',(workflow_execution_id,delivery_id))
                return
            if row['state'] not in ('dispatching','workflow_started'):raise ValueError('Dispatch state conflict')
            c.execute('UPDATE soc.tracecat_deliveries SET state=%s,workflow_execution_id=%s,reason=%s,updated_at=now() WHERE delivery_id=%s',(state,workflow_execution_id,error_code or '',delivery_id))
    def recover_dispatching(self):
        with self.db.connect() as c:
            return c.execute("UPDATE soc.tracecat_deliveries SET state='outcome_unknown',reason='dispatch_crash_requires_reconciliation' WHERE state='dispatching' AND updated_at<now()-interval '60 seconds'").rowcount
