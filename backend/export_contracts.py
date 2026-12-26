"""Export executable OpenAPI plus strict event JSON schema; no runtime secrets."""
import json,sys
from pathlib import Path
import yaml
sys.path.insert(0,str(Path(__file__).parent))
from app.main import create_app
from app.models import EventInput
ROOT=Path(__file__).resolve().parents[1]
app=create_app()
spec=app.openapi()
# FastAPI custom dependency does not infer these schemes automatically.
spec.setdefault('components',{})['securitySchemes']={'ScopedBearer':{'type':'http','scheme':'bearer'},'LocalSession':{'type':'apiKey','in':'cookie','name':'th_session'}}
for path,methods in spec['paths'].items():
    for method,operation in methods.items():
        if method in ('get','post','put','delete','patch') and path not in ('/health/live','/api/v1/auth/login'):
            operation['security']=[{'ScopedBearer':[]},{'LocalSession':[]}]
(ROOT/'contracts/openapi.yaml').write_text(yaml.safe_dump(spec,sort_keys=False))
(ROOT/'contracts/events/event-input.v1.schema.json').write_text(json.dumps(EventInput.model_json_schema(),indent=2))
print('Exported OpenAPI 3.1 and EventInput schema; configuration omitted.')
