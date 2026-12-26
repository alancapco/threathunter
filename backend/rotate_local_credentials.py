"""Rotate generated application-only local credentials without touching project .env."""
import json,os,secrets,subprocess
from pathlib import Path
from urllib.parse import quote
from app.config import Settings

def main():
    settings=Settings.load();path=Path(settings.config_path);data=json.loads(path.read_text())
    api=secrets.token_urlsafe(36);worker=secrets.token_urlsafe(36)
    command=f"ALTER ROLE th_api PASSWORD '{api}'; ALTER ROLE th_worker PASSWORD '{worker}'; DELETE FROM soc.sessions;"
    result=subprocess.run(['docker','exec','-i','threathunter-postgres-1','psql','-X','-q','-v','ON_ERROR_STOP=1','-U','soc_admin','-d','soc'],input=command,text=True,capture_output=True)
    if result.returncode:raise RuntimeError('Credential rotation failed; output redacted')
    data['database_url']=f'postgresql://th_api:{quote(api)}@127.0.0.1:55432/soc';data['worker_database_url']=f'postgresql://th_worker:{quote(worker)}@127.0.0.1:55432/soc'
    data['credentials']={secrets.token_urlsafe(36):identity for identity in data['credentials'].values()}
    data['operator']['password']=secrets.token_urlsafe(24)
    fd=os.open(path,os.O_WRONLY|os.O_TRUNC)
    with os.fdopen(fd,'w') as f:json.dump(data,f)
    print('Generated application credentials rotated; local sessions invalidated; original project credentials untouched.')
if __name__=='__main__':main()
