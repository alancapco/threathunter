"""Local configuration; credentials are never logged or returned by the API."""
import json, os
from dataclasses import dataclass,field
from pathlib import Path
from urllib.parse import unquote, urlsplit


def database_target(url):
    """Canonical PostgreSQL endpoint, excluding credentials, query and fragment."""
    parsed=urlsplit(url)
    scheme=parsed.scheme.lower()
    if scheme in ('postgres','postgresql'):
        scheme='postgresql'
    host=(parsed.hostname or '').lower()
    if host=='localhost':
        host='127.0.0.1'
    try:
        port=parsed.port
    except ValueError as exc:
        raise ValueError('Invalid PostgreSQL URL port') from exc
    if port is None and scheme=='postgresql':
        port=5432
    database=unquote(parsed.path).lstrip('/')
    return (scheme,host,port,database)


def database_username(url):
    return (unquote(urlsplit(url).username) if urlsplit(url).username else '').lower()

@dataclass
class Settings:
    database_url: str = field(repr=False)
    worker_database_url: str = field(repr=False)
    credentials: dict = field(repr=False)
    operator: dict = field(repr=False)
    bridge_token: str = field(default='', repr=False)
    case_base_url: str = field(default='', repr=False)
    tracecat_webhook_key: str = field(default='', repr=False)
    llm_base_url: str = field(default='', repr=False)
    llm_api_key: str = field(default='', repr=False)
    llm_model: str = ''
    llm_api_style: str = 'chat_completions'
    llm_timeout_seconds: int = 60
    llm_max_retries: int = 1
    sandbox_control_url: str = field(default='', repr=False)
    sandbox_ca_cert: str = field(default='', repr=False)
    sandbox_client_cert: str = field(default='', repr=False)
    sandbox_client_key: str = field(default='', repr=False)
    tracecat_api_url: str = field(default='', repr=False)
    tracecat_webhook_key: str = field(default='', repr=False)
    tracecat_workspace_id: str = field(default='', repr=False)
    tracecat_api_token: str = field(default='', repr=False)
    auto_signin: bool = False
    p2_isolate_enabled: bool = False
    action_auth_database_url: str = field(default='', repr=False)
    action_database_url: str = field(default='', repr=False)
    config_path: str = ''
    def __post_init__(self):
        if self.p2_isolate_enabled:
            if not self.action_auth_database_url or not self.action_database_url:
                raise ValueError('P2 isolate enabled requires dedicated action authentication and action database URLs')
            runtime_target=database_target(self.database_url)
            if database_target(self.action_auth_database_url) == runtime_target or database_target(self.action_database_url) == runtime_target:
                raise ValueError('P2 isolate URLs must not reuse runtime database_url')
            if database_username(self.action_auth_database_url) != 'th_auth' or database_username(self.action_database_url) != 'th_action_api':
                raise ValueError('P2 isolate URLs must use th_auth and th_action_api roles')
    def __repr__(self):return f'Settings(config_path={self.config_path!r})'
    @classmethod
    def load(cls):
        path=Path(os.environ.get('THREATHUNTER_CONFIG',Path(__file__).parents[1]/'.runtime.json'))
        data=json.loads(path.read_text())
        # Override bridge_token from file if specified via environment
        token_file=os.environ.get('THREATHUNTER_TRACECAT_BRIDGE_TOKEN_FILE')
        if token_file:
            data['bridge_token']=Path(token_file).read_text().strip()
        data['auto_signin']=os.environ.get('AUTO_SIGNIN','').lower() in ('1','true','yes','on')
        if os.environ.get('THREATHUNTER_DATABASE_URL'):
            data['database_url']=os.environ['THREATHUNTER_DATABASE_URL']
        if os.environ.get('THREATHUNTER_WORKER_DATABASE_URL'):
            data['worker_database_url']=os.environ['THREATHUNTER_WORKER_DATABASE_URL']
        data['llm_base_url']=os.environ.get('LLM_BASE_URL',data.get('llm_base_url',''))
        data['llm_api_key']=os.environ.get('LLM_API_KEY',data.get('llm_api_key',''))
        data['llm_model']=os.environ.get('LLM_MODEL',data.get('llm_model',''))
        data['llm_api_style']=os.environ.get('LLM_API_STYLE',data.get('llm_api_style','chat_completions'))
        data['llm_timeout_seconds']=int(os.environ.get('LLM_TIMEOUT_SECONDS',data.get('llm_timeout_seconds',60)))
        data['llm_max_retries']=int(os.environ.get('LLM_MAX_RETRIES',data.get('llm_max_retries',1)))
        data['sandbox_control_url']=os.environ.get('SANDBOX_CONTROL_URL',data.get('sandbox_control_url',''))
        data['sandbox_ca_cert']=os.environ.get('SANDBOX_CA_CERT',data.get('sandbox_ca_cert',''))
        data['sandbox_client_cert']=os.environ.get('SANDBOX_CLIENT_CERT',data.get('sandbox_client_cert',''))
        data['sandbox_client_key']=os.environ.get('SANDBOX_CLIENT_KEY',data.get('sandbox_client_key',''))
        data['tracecat_api_url']=os.environ.get('TRACECAT_API_URL',data.get('tracecat_api_url',''))
        data['tracecat_webhook_key']=os.environ.get('TRACECAT_WEBHOOK_KEY',data.get('tracecat_webhook_key',''))
        data['tracecat_workspace_id']=os.environ.get('TRACECAT_WORKSPACE_ID',data.get('tracecat_workspace_id',''))
        data['tracecat_api_token']=os.environ.get('TRACECAT_API_TOKEN',data.get('tracecat_api_token',''))
        return cls(**data,config_path=str(path))
