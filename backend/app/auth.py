"""Scoped local authentication using standard libraries and durable server sessions."""
import hashlib,secrets,base64,os
from datetime import datetime,timezone,timedelta
from fastapi import Request
from .repository import QueryFacade

def digest(value):return hashlib.sha256(value.encode()).hexdigest()

def action_password_hash(password,salt=None):
    """Versioned scrypt credential encoding; parameters are fixed by scheme v1."""
    salt=salt or secrets.token_bytes(16)
    derived=hashlib.scrypt(password.encode(),salt=salt,n=2**14,r=8,p=1,dklen=32)
    return 'scrypt$v1$16384$8$1$'+base64.urlsafe_b64encode(salt).decode()+'$'+base64.urlsafe_b64encode(derived).decode()

def verify_action_password(password,encoded):
    try:
        scheme,version,n,r,p,salt,expected=encoded.split('$',6)
        if (scheme,version,n,r,p)!=('scrypt','v1','16384','8','1'):return False
        salt_bytes=base64.urlsafe_b64decode(salt.encode())
        expected_bytes=base64.urlsafe_b64decode(expected.encode())
        if len(salt_bytes)!=16 or len(expected_bytes)!=32:return False
        actual=hashlib.scrypt(password.encode(),salt=salt_bytes,n=2**14,r=8,p=1,dklen=32)
        return secrets.compare_digest(actual,expected_bytes)
    except (ValueError,TypeError,UnicodeError):
        return False


def action_feature_enabled(settings):
    """P2 is opt-in and needs separate read-only auth and action connections."""
    return bool(
        getattr(settings,'p2_isolate_enabled',False)
        and getattr(settings,'action_auth_database_url',None)
        and getattr(settings,'action_database_url',None)
    )


def require_action_feature(request):
    if not action_feature_enabled(request.app.state.settings):
        raise PermissionError('FORBIDDEN')
    if not getattr(request.app.state,'action_auth_database',None) or not getattr(request.app.state,'action_database',None):
        raise PermissionError('FORBIDDEN')


def authenticate_action(request:Request):
    """Resolve a P2 subject only from its opaque server-side action session."""
    require_action_feature(request)
    token=request.cookies.get('th_action_session')
    if not token:raise PermissionError('UNAUTHENTICATED')
    session_hash=digest(token)
    with request.app.state.action_database.connect() as c:
        row=c.execute('SELECT * FROM soc.action_session_current(%s)',(session_hash,)).fetchone()
    if not row:raise PermissionError('UNAUTHENTICATED')
    if request.method not in ('GET','HEAD','OPTIONS'):
        csrf=request.headers.get('x-csrf-token','')
        if not secrets.compare_digest(digest(csrf),row['csrf_hash']):raise PermissionError('FORBIDDEN')
        origin=request.headers.get('origin')
        if origin and origin not in ('http://127.0.0.1:8088','http://localhost:8088','http://127.0.0.1:5173','http://localhost:5173','http://127.0.0.1:5178','http://localhost:5178'):raise PermissionError('FORBIDDEN')
    return {'identity_id':str(row['identity_id']),'role':row['role'],'sources':row['source_scope'],'session_hash':session_hash,'auth_kind':'action_session'}

def authenticate(request:Request):
    settings=request.app.state.settings;db=request.app.state.database
    auth=request.headers.get('authorization','')
    if auth.startswith('Bearer '):
        token=auth[7:]
        for expected,identity in settings.credentials.items():
            if secrets.compare_digest(token,expected):return {**identity,'auth_kind':'bearer'}
        raise PermissionError('UNAUTHENTICATED')
    session=request.cookies.get('th_session')
    if session:
        with db.connect() as c:
            row=c.execute('SELECT * FROM soc.sessions WHERE session_hash=%s AND expires_at>now()',(digest(session),)).fetchone()
        if row:
            if request.method not in ('GET','HEAD','OPTIONS'):
                csrf=request.headers.get('x-csrf-token','')
                if not secrets.compare_digest(digest(csrf),row['csrf_hash']):raise PermissionError('FORBIDDEN')
                origin=request.headers.get('origin')
                if origin and origin not in ('http://127.0.0.1:8088','http://localhost:8088','http://127.0.0.1:5173','http://localhost:5173','http://127.0.0.1:5178','http://localhost:5178'):
                    raise PermissionError('FORBIDDEN')
            return {'caller':row['caller'],'role':row['role'],'sources':row['sources'],'auth_kind':'session'}
    raise PermissionError('UNAUTHENTICATED')

def allowed(identity,source):return QueryFacade(None,identity['sources']).allowed(source)

def require(identity,*roles):
    if identity['role'] not in roles:raise PermissionError('FORBIDDEN')
