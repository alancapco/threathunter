import httpx, pytest
from backend.app.llm_client import OpenAICompatibleClient, LLMUnavailable
from backend.app.sandbox_control import SandboxControlClient, SandboxControlError

def test_llm_rejects_external_http():
    with pytest.raises(LLMUnavailable): OpenAICompatibleClient('http://provider.example/v1','k','m')

def test_llm_rejects_redirects_and_embedded_credentials():
    with pytest.raises(LLMUnavailable): OpenAICompatibleClient('https://u:p@provider.example/v1','k','m')

def test_llm_posts_chat_completion(monkeypatch):
    seen={}
    class Response:
        status_code=200
        def raise_for_status(self): pass
        def json(self): return {'model':'shared-model','choices':[{'message':{'content':'ok'}}],'usage':{'total_tokens':2}}
    class Client:
        def __init__(self,**kwargs): seen['kwargs']=kwargs
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,url,**kwargs): seen['url']=url;seen['request']=kwargs;return Response()
    monkeypatch.setattr(httpx,'Client',Client)
    result=OpenAICompatibleClient('https://provider.example/v1','secret','shared-model').complete([{'role':'user','content':'x'}])
    assert result.content=='ok';assert seen['url']=='https://provider.example/v1/chat/completions';assert seen['request']['json']['temperature']==0

def test_sandbox_control_requires_receipt(monkeypatch):
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'state':'revoked','session_ref':'s1'}
    class Client:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,*args,**kwargs): return Response()
    monkeypatch.setattr(httpx,'Client',Client)
    result=SandboxControlClient('https://sandbox.local','ca.pem','client.pem','key.pem').revoke('s1','scope-a')
    assert result.state=='revoked';assert result.session_ref=='s1'

def test_sandbox_control_unknown_on_transport(monkeypatch):
    class Client:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,*args,**kwargs): raise httpx.ConnectError('down')
    monkeypatch.setattr(httpx,'Client',Client)
    with pytest.raises(SandboxControlError,match='outcome unknown'):
        SandboxControlClient('https://sandbox.local','ca.pem','client.pem','key.pem').status('s1','scope-a')
