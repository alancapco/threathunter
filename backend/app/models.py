"""Strict intake and bounded query contracts; no mutable security verdicts."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', populate_by_name=True)

class EntityInput(Strict):
    type: str = Field(default='principal', max_length=80)
    external_id: str = Field(min_length=1, max_length=256)
    display_name: str | None = Field(default=None, max_length=256)

class SessionInput(Strict):
    external_id: str = Field(min_length=1,max_length=256)

class Provenance(Strict):
    kind: Literal['synthetic_replay','sandbox_observed']
    scenario_id: str = Field(min_length=1,max_length=100)
    run_id: UUID
    fixture_version: str | None = Field(default=None,max_length=80)

class EventInput(Strict):
    source: str = Field(min_length=1,max_length=200,pattern=r'^[a-zA-Z0-9_.:/-]+$')
    source_event_id: str = Field(min_length=1,max_length=200)
    event_time: datetime
    event_type: Literal['auth.login','file.read','session.revoked','session.access_checked','session.created','export.authorized']
    schema_version: Literal['1.0']
    parser_version: str = Field(min_length=1,max_length=80)
    provenance: Provenance
    principal: EntityInput | None = None
    session: SessionInput | None = None
    application: SessionInput | None = None
    object: EntityInput | None = None
    outcome: Literal['success','failure'] | None = None
    payload: dict = Field(default_factory=dict)

    @field_validator('event_time')
    @classmethod
    def utc(cls,value):
        if value.tzinfo is None:
            raise ValueError('Timezone is required')
        return value.astimezone(timezone.utc)

    @model_validator(mode='after')
    def bounded(self):
        import json
        if len(json.dumps(self.payload)) > 16384:
            raise ValueError('Payload exceeds 16 KiB')
        if self.event_type == 'auth.login' and (not self.principal or not self.outcome):
            raise ValueError('Login requires principal and outcome')
        if self.event_type == 'file.read' and (not self.session or not self.object):
            raise ValueError('Read requires session and object')
        forbidden={'password','access_token','refresh_token','session_token','api_key','authorization'}
        def check(value):
            if isinstance(value,dict):
                if forbidden & {str(k).lower() for k in value}: raise ValueError('Secret-like fields are prohibited')
                for v in value.values(): check(v)
            elif isinstance(value,list):
                for v in value: check(v)
        check(self.payload)
        return self

class IngestBatch(Strict):
    schema_version: Literal['1.0']
    batch_id: UUID
    records: list[dict] = Field(min_length=1,max_length=500)

class ScenarioRequest(Strict):
    fixture_id: Literal['A','B','C']
    fixture_version: Literal['1.0'] = '1.0'
    run_id: UUID
    seed: int = Field(default=17,ge=0,le=2147483647)

class GraphQuery(Strict):
    sources: list[str] = Field(min_length=1,max_length=10)
    from_time: datetime = Field(alias='from')
    to: datetime
    roots: list[UUID] = Field(default_factory=list,max_length=10)
    depth: int = Field(default=2,ge=1,le=3)
    max_nodes: int = Field(default=200,ge=1,le=200)
    max_edges: int = Field(default=500,ge=1,le=500)
    assertion_types: list[Literal['observed','rule_derived','hypothesis']] = Field(default_factory=lambda:['observed','rule_derived'])  # type: ignore[arg-type]

class ResetRequest(Strict):
    confirmation_id: UUID
    expected_version: Literal['1'] = '1'

class CaseProjection(Strict):
    id: str = Field(min_length=1,max_length=200)
    short_id: str | None = Field(default=None,max_length=50)
    status: Literal['open','closed','investigating'] | None = None
    priority: Literal['unknown','low','medium','high','critical'] | None = None
    severity: Literal['unknown','informational','low','medium','high','critical','fatal'] | None = None
    verdict: Literal['unknown','benign','suspicious','malicious'] | None = None
    assignee_id: str | None = Field(default=None,max_length=100)
    updated_at: datetime
    payload_marker: dict

class TracecatReceipt(Strict):
    contract_version: Literal['1.0']
    receipt_id: UUID
    delivery_id: UUID
    attempt_id: UUID
    message_id: UUID
    external_key: str = Field(min_length=1,max_length=200)
    operation: Literal['ensure','reconcile','refresh']
    result: Literal['created','found','refreshed','not_found','conflict','failed']
    workflow_id: str = Field(min_length=1,max_length=200)
    workflow_revision: str = Field(min_length=1,max_length=100)
    workflow_execution_id: str | None = Field(default=None,max_length=200)
    case: CaseProjection | None = None
    observed_at: datetime
    error_code: str | None = Field(default=None,max_length=100)

class LoginRequest(Strict):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)
