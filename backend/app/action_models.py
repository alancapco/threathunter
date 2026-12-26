"""P2 action request contracts. Actor identity is always server-side session derived."""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class ActionLogin(Strict):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=1024)


class ActionRequestCreate(Strict):
    action_type: Literal['sandbox.session.revoke']
    target: dict
    evidence: dict
    expected_revision: str = Field(min_length=1, max_length=200)
    expires_at: datetime
    idempotency_key: str = Field(min_length=1, max_length=200)


class ActionDecision(Strict):
    decision: Literal['approve', 'reject']
    reason: str = Field(min_length=1, max_length=1000)
    expected_revision: str = Field(min_length=1, max_length=200)
