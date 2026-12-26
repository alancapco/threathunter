"""Least-privilege mTLS sandbox control client with explicit unknown outcomes."""
from dataclasses import dataclass
import httpx

class SandboxControlError(RuntimeError): pass
@dataclass
class ControlResult:
    state:str
    session_ref:str
    raw:dict

class SandboxControlClient:
    def __init__(self,base_url:str,ca_cert:str,client_cert:str,client_key:str,timeout:float=5):
        if not base_url or not ca_cert or not client_cert or not client_key: raise SandboxControlError('Sandbox mTLS control is not configured')
        self.base_url=base_url.rstrip('/');self.verify=ca_cert;self.cert=(client_cert,client_key);self.timeout=timeout
    def _post(self,path,payload):
        try:
            with httpx.Client(timeout=self.timeout,follow_redirects=False,trust_env=False,verify=self.verify,cert=self.cert) as client:
                r=client.post(self.base_url+path,headers={'Content-Type':'application/json'},json=payload)
            r.raise_for_status();data=r.json()
            if not isinstance(data,dict) or not isinstance(data.get('session_ref'),str):raise SandboxControlError('Sandbox returned invalid control receipt')
            return data
        except (httpx.HTTPError,ValueError) as exc: raise SandboxControlError(f'Sandbox control outcome unknown: {type(exc).__name__}') from exc
    def status(self,session_ref,scope):
        data=self._post('/v1/control/session-status',{'session_ref':session_ref,'scope':scope})
        return ControlResult(data['state'],data['session_ref'],data)
    def revoke(self,session_ref,scope):
        data=self._post('/v1/control/session-revoke',{'session_ref':session_ref,'scope':scope})
        return ControlResult(data['state'],data['session_ref'],data)
