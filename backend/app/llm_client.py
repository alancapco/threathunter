"""Bounded OpenAI-compatible Chat Completions adapter for read-only assistance."""
from dataclasses import dataclass
from urllib.parse import urlsplit
import httpx

@dataclass
class LLMResult:
    content: str
    model: str
    usage: dict | None

class LLMUnavailable(RuntimeError):
    pass

class OpenAICompatibleClient:
    def __init__(self,base_url:str,api_key:str,model:str,timeout:int=60,max_retries:int=1):
        if not base_url or not api_key or not model:
            raise LLMUnavailable('Model configuration is incomplete')
        parsed=urlsplit(base_url)
        if parsed.scheme not in ('https','http') or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise LLMUnavailable('Model endpoint URL is not allowed')
        if parsed.scheme=='http' and parsed.hostname not in ('127.0.0.1','localhost','::1'):
            raise LLMUnavailable('Model endpoint must use HTTPS outside loopback')
        if max_retries<0 or max_retries>1: raise LLMUnavailable('Model retry budget is invalid')
        self.base_url=base_url.rstrip('/')
        self.api_key=api_key
        self.model=model
        self.timeout=timeout
        self.max_retries=max_retries
    def complete(self,messages:list[dict],max_tokens:int=800)->LLMResult:
        if len(messages)>20 or max_tokens<1 or max_tokens>2000: raise LLMUnavailable('Model request budget exceeded')
        payload={'model':self.model,'messages':messages,'max_tokens':max_tokens,'temperature':0}
        attempts=0
        while True:
            try:
                with httpx.Client(timeout=self.timeout,follow_redirects=False,trust_env=False) as client:
                    response=client.post(self.base_url+'/chat/completions',headers={'Authorization':f'Bearer {self.api_key}','Content-Type':'application/json'},json=payload)
                if response.status_code in (429,500,502,503,504) and attempts<self.max_retries:
                    attempts+=1;continue
                response.raise_for_status()
                data=response.json(); choices=data.get('choices') or []
                if not choices or not isinstance(choices[0].get('message',{}).get('content'),str): raise LLMUnavailable('Model returned an invalid response')
                return LLMResult(choices[0]['message']['content'],data.get('model',self.model),data.get('usage'))
            except (httpx.HTTPError,ValueError) as exc:
                if attempts<self.max_retries: attempts+=1;continue
                raise LLMUnavailable(f'Model request failed: {type(exc).__name__}') from exc

def configured(settings):
    return bool(settings.llm_base_url and settings.llm_api_key and settings.llm_model and settings.llm_api_style=='chat_completions')
