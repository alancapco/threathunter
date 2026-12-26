"""Tracecat webhook dispatch and read-only case lookup.

Security invariants (frozen G5 spec v1.0, section 7.3 and 8):
  * One webhook POST per dispatch. Connection failures before the request is
    known to have reached the server are retried <=5 with backoff; any
    ambiguous reply (timeout after send, redirect, non-2xx, malformed body)
    becomes outcome_unknown and is NEVER re-sent, because a retry could start a
    second case-create workflow.
  * The outbound auth is only the webhook API key, always in the
    ``x-tracecat-api-key`` header. URLs, keys and capabilities are never logged.
  * Case lookup is read-only, cursor-paginated and bounded; it never creates.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol
from urllib.parse import urlparse
import json
import logging
import time

import httpx


class _WebhookLogFilter(logging.Filter):
    """httpx INFO otherwise logs the secret-bearing request URL."""
    def filter(self, record: logging.LogRecord) -> bool:
        return '/webhooks/' not in record.getMessage()


_httpx_logger = logging.getLogger('httpx')
if not any(isinstance(item, _WebhookLogFilter) for item in _httpx_logger.filters):
    _httpx_logger.addFilter(_WebhookLogFilter())

MAX_DISPATCH_ATTEMPTS = 5
MAX_REPLY_BYTES = 16384
BACKOFF_SECONDS = (0.0, 0.1, 0.2, 0.4, 0.8)
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 15.0

# Frozen spec 7.3 payload contract. Set is exact; no extra/renamed keys.
DISPATCH_FIELDS = frozenset({
    'contract_version', 'operation', 'message_id', 'delivery_id', 'attempt_id',
    'alert_id', 'external_key', 'callback_capability', 'scenario_id', 'run_id',
    'provenance_kind', 'rule', 'summary', 'evidence_refs', 'known_case_id',
})
DISPATCH_OPERATIONS = frozenset({'ensure', 'refresh'})


@dataclass(frozen=True)
class TracecatConfig:
    webhook_url: str = field(repr=False)
    webhook_key: str = field(repr=False)
    operation: str
    workflow_id: str
    workflow_revision: str
    enabled: bool = False

    def __post_init__(self):
        parsed = urlparse(self.webhook_url)
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Webhook URL credentials/query/fragment prohibited')
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
            raise ValueError('Absolute webhook URL required')
        if parsed.scheme == 'http' and parsed.hostname not in {'127.0.0.1', 'localhost', '::1', 'api', 'caddy', 'threathunter-tracecat-caddy'}:
            raise ValueError('Plain HTTP restricted to approved loopback/internal lab gateway')
        expected = '/api/webhooks/' + self.workflow_id + '/'
        if not parsed.path.startswith(expected) or '/' in parsed.path[len(expected):] or not parsed.path[len(expected):]:
            raise ValueError('Exact published webhook URL required')
        if self.operation not in DISPATCH_OPERATIONS or not self.workflow_revision or not self.webhook_key:
            raise ValueError('Pinned operation/revision and webhook key required')


@dataclass(frozen=True)
class DispatchResult:
    state: str  # workflow_started | outcome_unknown | blocked | dead_letter
    workflow_execution_id: str | None = None
    error_code: str | None = None


class DeliveryRepository(Protocol):
    def prepare_dispatch(self, delivery_id: str) -> dict: ...

    def finish_dispatch(
        self, delivery_id: str, *, state: str,
        workflow_execution_id: str | None, error_code: str | None,
    ) -> None: ...


def build_dispatch_payload(prepared: dict[str, Any], operation: str) -> dict[str, Any]:
    """Validate the backend-frozen dispatch envelope into the exact 7.3 shape.

    Raises ValueError (fail closed) if the backend omitted or added a field;
    the adapter must never fabricate an attempt/message/workflow identity.
    """
    if not isinstance(prepared, dict):
        raise ValueError('Dispatch envelope must be a mapping')
    actual = set(prepared)
    if actual != DISPATCH_FIELDS:
        missing = sorted(DISPATCH_FIELDS - actual)
        extra = sorted(actual - DISPATCH_FIELDS)
        raise ValueError(f'Dispatch envelope mismatch: missing={missing} extra={extra}')
    if prepared['contract_version'] != '1.0' or prepared['operation'] != operation:
        raise ValueError('Dispatch contract/operation mismatch')
    rule = prepared['rule']
    if not isinstance(rule, dict) or set(rule) != {'id', 'version'}:
        raise ValueError('Dispatch rule must be exactly {id,version}')
    refs = prepared['evidence_refs']
    if not isinstance(refs, list) or len(refs) > 100:
        raise ValueError('evidence_refs must be a bounded list')
    for ref in refs:
        if not isinstance(ref, dict) or set(ref) != {'event_time', 'event_id'}:
            raise ValueError('Each evidence ref must be exactly {event_time,event_id}')
    for key in ('message_id', 'delivery_id', 'attempt_id', 'alert_id', 'external_key',
                'callback_capability', 'scenario_id', 'run_id', 'provenance_kind', 'summary'):
        if not isinstance(prepared[key], str) or not prepared[key]:
            raise ValueError(f'Dispatch field {key} must be a non-empty string')
    if prepared['known_case_id'] is not None and not isinstance(prepared['known_case_id'], str):
        raise ValueError('known_case_id must be a string or null')
    return {key: prepared[key] for key in DISPATCH_FIELDS}


class TracecatWebhookClient:
    def __init__(
        self, config: TracecatConfig, *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
    ):
        self.config = config
        self.transport = transport
        self.sleep = sleep or time.sleep

    @staticmethod
    def _pre_send_error(exc: BaseException) -> bool:
        """True only when the request was not known to reach the server."""
        return isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))

    def send(self, payload: dict[str, Any]) -> DispatchResult:
        """POST one strictly-validated payload; bounded retry only for pre-send failures."""
        if not self.config.enabled:
            return DispatchResult('blocked', error_code='INTEGRATION_NOT_PROVISIONED')
        strict = build_dispatch_payload(payload, self.config.operation)
        last_error = 'WEBHOOK_CONNECT_FAILED'
        for attempt in range(MAX_DISPATCH_ATTEMPTS):
            try:
                with httpx.Client(
                    timeout=httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
                    follow_redirects=False,
                    trust_env=False,
                    transport=self.transport,
                ) as client:
                    # Only the webhook API key leaves the process; never in URL/query/body.
                    with client.stream(
                        'POST', self.config.webhook_url, json=strict,
                        headers={'x-tracecat-api-key': self.config.webhook_key},
                    ) as response:
                        if not (200 <= response.status_code < 300):
                            # A reply means the request arrived; do not resend.
                            return DispatchResult('outcome_unknown', error_code='WEBHOOK_REPLY_UNCONFIRMED')
                        body = b''
                        for chunk in response.iter_bytes():
                            body += chunk
                            if len(body) > MAX_REPLY_BYTES:
                                return DispatchResult('outcome_unknown', error_code='WEBHOOK_REPLY_TOO_LARGE')
                value = json.loads(body)
                if not isinstance(value, dict):
                    return DispatchResult('outcome_unknown', error_code='WEBHOOK_REPLY_INVALID')
                execution = value.get('wf_exec_id')
                if value.get('wf_id') not in (None, self.config.workflow_id) or not isinstance(execution, str) or not execution or len(execution) > 512:
                    return DispatchResult('outcome_unknown', error_code='WEBHOOK_REPLY_INVALID')
                return DispatchResult('workflow_started', workflow_execution_id=execution)
            except Exception as exc:  # noqa: BLE001 - classified below, never leaked to logs
                if self._pre_send_error(exc):
                    if attempt < MAX_DISPATCH_ATTEMPTS - 1:
                        self.sleep(BACKOFF_SECONDS[attempt])
                        last_error = 'WEBHOOK_CONNECT_FAILED'
                        continue
                    # Request never reached the server on any attempt: safe dead-letter.
                    return DispatchResult('dead_letter', error_code='WEBHOOK_CONNECT_FAILED')
                if isinstance(exc, (httpx.HTTPError, ValueError, TypeError, json.JSONDecodeError)):
                    # Sent request with no trustworthy reply: may have started upstream work.
                    last_error = 'WEBHOOK_RESPONSE_UNCONFIRMED'
                else:
                    last_error = 'WEBHOOK_TRANSPORT_UNCONFIRMED'
                return DispatchResult('outcome_unknown', error_code=last_error)
        return DispatchResult('dead_letter', error_code=last_error)

    def dispatch(self, repository: DeliveryRepository, delivery_id: str) -> DispatchResult:
        if not self.config.enabled:
            return DispatchResult('blocked', error_code='INTEGRATION_NOT_PROVISIONED')
        prepared = repository.prepare_dispatch(delivery_id)
        result = self.send(prepared)
        repository.finish_dispatch(
            delivery_id, state=result.state,
            workflow_execution_id=result.workflow_execution_id,
            error_code=result.error_code,
        )
        return result


# ---- Read-only, bounded case lookup (reconciliation worker) -----------------

@dataclass(frozen=True)
class CaseLookupResult:
    status: str  # one | none | conflict | incomplete
    cases: tuple[dict[str, Any], ...] = ()
    error_code: str | None = None


class TracecatCaseLookup:
    """Read-only cursor-paginated lookup of cases by exact payload marker.

    Uses the supported GET /workspaces/{ws}/cases REST contract with
    include_payload=true. Iteration is capped; if the cap is reached before the
    search is exhaustive, status is ``incomplete`` and the caller must not
    authorize a create. Auth token is supplied via a callable and never logged.
    """

    def __init__(
        self, *, api_base_url: str, workspace_id: str,
        token_provider: Callable[[], str],
        transport: httpx.BaseTransport | None = None,
        max_pages: int = 20, page_size: int = 100,
    ):
        parsed = urlparse(api_base_url)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
            raise ValueError('Absolute cases API base URL required')
        if parsed.scheme == 'http' and parsed.hostname not in {'127.0.0.1', 'localhost', '::1', 'api', 'caddy', 'threathunter-tracecat-caddy'}:
            raise ValueError('Plain HTTP restricted to approved loopback/internal lab gateway')
        if not callable(token_provider) or not workspace_id:
            raise ValueError('Token provider and workspace id required')
        if not (1 <= page_size <= 200) or not (1 <= max_pages <= 100):
            raise ValueError('Bounds out of range')
        self.api_base_url = api_base_url.rstrip('/')
        self.workspace_id = workspace_id
        self.token_provider = token_provider
        self.transport = transport
        self.max_pages = max_pages
        self.page_size = page_size

    def lookup(self, *, external_key: str) -> CaseLookupResult:
        if not external_key or not isinstance(external_key, str):
            raise ValueError('external_key required')
        matches: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        with httpx.Client(
            timeout=httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
            follow_redirects=False, trust_env=False, transport=self.transport,
        ) as client:
            for _ in range(self.max_pages):
                params: dict[str, Any] = {
                    'limit': self.page_size, 'include_payload': 'true',
                    'order_by': 'created_at', 'sort': 'asc',
                }
                if cursor:
                    if cursor in seen_cursors:
                        return CaseLookupResult('incomplete', error_code='CURSOR_LOOP')
                    seen_cursors.add(cursor)
                    params['cursor'] = cursor
                response = client.get(
                    f'{self.api_base_url}/api/workspaces/{self.workspace_id}/cases',
                    params=params,
                    headers={'Authorization': f'Bearer {self.token_provider()}'},
                )
                if response.status_code != 200:
                    return CaseLookupResult('incomplete', error_code='CASE_LIST_FAILED')
                try:
                    page = response.json()
                except ValueError:
                    return CaseLookupResult('incomplete', error_code='CASE_LIST_INVALID')
                items = page.get('items')
                if not isinstance(items, list):
                    return CaseLookupResult('incomplete', error_code='CASE_LIST_INVALID')
                for case in items:
                    marker = (case.get('payload') or {}).get('external_key')
                    if marker == external_key:
                        matches.append(case)
                        if len(matches) > 1:
                            return CaseLookupResult('conflict', tuple(matches))
                if page.get('has_more'):
                    cursor = page.get('next_cursor')
                    if not isinstance(cursor, str) or not cursor:
                        return CaseLookupResult('incomplete', error_code='CURSOR_MISSING')
                    continue
                break
            else:
                return CaseLookupResult('incomplete', error_code='PAGE_LIMIT_REACHED')
        if len(matches) == 1:
            return CaseLookupResult('one', (matches[0],))
        if not matches:
            return CaseLookupResult('none')
        return CaseLookupResult('conflict', tuple(matches))
