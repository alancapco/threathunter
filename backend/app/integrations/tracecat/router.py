"""Authenticated narrow bridge routes; repository owns all durable safety decisions."""
from __future__ import annotations
from datetime import datetime
from secrets import compare_digest
from typing import Literal, Protocol, Any
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

class StrictModel(BaseModel):
    model_config=ConfigDict(extra='forbid')

class Claim(StrictModel):
    attempt_id: UUID
    operation: Literal['ensure','reconcile','refresh']
    external_key: str=Field(min_length=1,max_length=256)
    workflow_id: str=Field(min_length=1,max_length=256)
    workflow_revision: str=Field(min_length=1,max_length=128)

class Permit(StrictModel):
    attempt_id: UUID
    external_key: str=Field(min_length=1,max_length=256)
    lookup_complete: bool
    matches: list[str]=Field(max_length=2)

class CaseProjection(StrictModel):
    id: str=Field(min_length=1,max_length=256)
    short_id: str | None=Field(default=None,max_length=256)
    status: str=Field(min_length=1,max_length=128)
    priority: str=Field(min_length=1,max_length=128)
    severity: str=Field(min_length=1,max_length=128)
    verdict: str | None=Field(default=None,max_length=128)
    updated_at: datetime
    payload_marker: dict[str,Any]

class Receipt(StrictModel):
    contract_version: Literal['1.0']
    receipt_id: UUID
    delivery_id: UUID
    attempt_id: UUID
    message_id: UUID
    external_key: str=Field(min_length=1,max_length=256)
    operation: Literal['ensure','reconcile','refresh']
    result: Literal['created','found','refreshed','not_found','conflict','failed']
    workflow_id: str=Field(min_length=1,max_length=256)
    workflow_revision: str=Field(min_length=1,max_length=128)
    workflow_execution_id: str | None=Field(default=None,max_length=512)
    case: CaseProjection | None=None
    observed_at: datetime
    error_code: str | None=Field(default=None,max_length=128)

class BridgeRepository(Protocol):
    def claim(self, delivery_id: str, **kwargs) -> dict: ...
    def issue_create_permit(self, delivery_id: str, **kwargs) -> dict: ...
    def record_receipt(self, receipt: dict, *, capability: str) -> dict: ...

def build_router(repository: BridgeRepository, bridge_token: str) -> APIRouter:
    if len(bridge_token)<32:
        raise ValueError('Random scoped bridge token of at least 32 characters required')
    router=APIRouter(prefix='/internal/v1/tracecat',tags=['tracecat-bridge'])
    def authorized(authorization: str | None=Header(default=None)):
        supplied=authorization or ''
        if not compare_digest(supplied.encode(),('Bearer '+bridge_token).encode()):
            raise HTTPException(401,'UNAUTHENTICATED')
    def invoke(method,*args,**kwargs):
        try: return {'data':method(*args,**kwargs)}
        except PermissionError: raise HTTPException(403,'FORBIDDEN') from None
        except KeyError: raise HTTPException(404,'NOT_FOUND') from None
        except ValueError: raise HTTPException(409,'OUTCOME_UNKNOWN_OR_IDENTITY_CONFLICT') from None
    @router.post('/deliveries/{delivery_id}/claim',dependencies=[Depends(authorized)])
    def claim(delivery_id: UUID,body: Claim):
        return invoke(repository.claim,str(delivery_id),**body.model_dump(mode='json'))
    @router.post('/deliveries/{delivery_id}/create-permit',dependencies=[Depends(authorized)])
    def permit(delivery_id: UUID,body: Permit):
        return invoke(repository.issue_create_permit,str(delivery_id),**body.model_dump(mode='json'))
    @router.post('/receipts',dependencies=[Depends(authorized)])
    def receipt(body: Receipt,x_tracecat_callback_capability: str=Header(min_length=32,max_length=256)):
        if body.result in {'created','found','refreshed'} and body.case is None:
            raise HTTPException(422,'CASE_PROJECTION_REQUIRED')
        if body.observed_at.utcoffset() is None or (body.case and body.case.updated_at.utcoffset() is None):
            raise HTTPException(422,'TIMEZONE_REQUIRED')
        return invoke(repository.record_receipt,body.model_dump(mode='json'),capability=x_tracecat_callback_capability)
    return router
