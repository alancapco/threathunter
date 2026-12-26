#!/usr/bin/env python3
"""Manual, isolated Tracecat real-case delivery acceptance.

This script never reads .env, retries an ambiguous POST, or connects to a known
runtime target. It is intentionally opt-in: every required value comes from the
shell environment supplied by the operator.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

REQUIRED = (
    "TRACECAT_API_BASE_URL",
    "TRACECAT_WORKSPACE_ID",
    "TRACECAT_API_TOKEN",
    "TRACECAT_WEBHOOK_URL",
    "TRACECAT_WEBHOOK_KEY",
    "TRACECAT_WORKFLOW_ID",
)
SUSPICIOUS = ("threathunter-postgres", "postgres-1", "runtime", "production", ".env")


class AcceptanceError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    api_base: str
    workspace: str
    token: str
    webhook: str
    webhook_key: str
    workflow: str
    timeout: float
    poll_seconds: float
    run_id: str
    alert_id: str


def _url(value: str, name: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise AcceptanceError(f"{name} must be an absolute HTTP(S) URL")
    target = f"{parsed.hostname}:{parsed.port}" if parsed.port else parsed.hostname
    if any(marker in target.lower() or marker in value.lower() for marker in SUSPICIOUS):
        raise AcceptanceError(f"{name} resembles a runtime/production target; refusing")
    return value.rstrip("/")


def load_config() -> Config:
    missing = [name for name in REQUIRED if not os.environ.get(name)]
    if missing:
        raise AcceptanceError("missing required environment variables: " + ", ".join(missing))
    api_base = _url(os.environ["TRACECAT_API_BASE_URL"], "TRACECAT_API_BASE_URL")
    webhook = _url(os.environ["TRACECAT_WEBHOOK_URL"], "TRACECAT_WEBHOOK_URL")
    if os.environ["TRACECAT_API_TOKEN"].startswith(("file:", "@")):
        raise AcceptanceError("token must be supplied directly by the operator, not read from a file")
    if api_base == webhook:
        raise AcceptanceError("API base and webhook URL must be distinct endpoints")
    run_id = "e2e-" + uuid.uuid4().hex
    return Config(api_base, os.environ["TRACECAT_WORKSPACE_ID"], os.environ["TRACECAT_API_TOKEN"], webhook,
                  os.environ["TRACECAT_WEBHOOK_KEY"], os.environ["TRACECAT_WORKFLOW_ID"], float(os.getenv("TRACECAT_E2E_TIMEOUT", "90")),
                  float(os.getenv("TRACECAT_E2E_POLL_SECONDS", "2")), run_id, "alert-" + uuid.uuid4().hex)


def _request(cfg: Config, method: str, url: str, *, body=None, idempotency=None, timeout=15):
    data = None if body is None else json.dumps(body, separators=(",", ":")).encode()
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if url == cfg.webhook:
        headers["x-tracecat-api-key"] = cfg.webhook_key
    if url == cfg.api_base or url.startswith(cfg.api_base + "/"):
        headers["Authorization"] = "Bearer " + cfg.token
    if idempotency:
        headers["X-Idempotency-Key"] = idempotency
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(1024 * 1024)
            try:
                value = json.loads(raw) if raw else {}
            except ValueError:
                value = {"_non_json": True}
            return response.status, value
    except HTTPError as exc:
        return exc.code, {"_http_error": True}
    except (URLError, TimeoutError, OSError) as exc:
        raise AcceptanceError("transport outcome UNKNOWN; no retry was attempted") from exc


def marker(cfg: Config) -> dict:
    return {"contract_version": "1.0", "operation": "ensure", "run_id": cfg.run_id,
            "alert_id": cfg.alert_id, "external_key": "threathunter-e2e-" + cfg.run_id,
            "scenario_id": "real-case-e2e", "summary": "[SYNTHETIC] isolated real-case E2E acceptance"}


def health(cfg: Config) -> None:
    status, _ = _request(cfg, "GET", cfg.api_base + "/api/health", timeout=10)
    if status != 200:
        raise AcceptanceError(f"Tracecat health precheck failed with HTTP {status}")


def create(cfg: Config, payload: dict) -> tuple[int, dict]:
    return _request(cfg, "POST", cfg.webhook, body=payload, idempotency=payload["external_key"], timeout=20)


def find_case(cfg: Config, external_key: str) -> dict | None:
    url = f"{cfg.api_base}/api/workspaces/{cfg.workspace}/cases?limit=100&include_payload=true&order_by=created_at&sort=asc"
    status, value = _request(cfg, "GET", url, timeout=15)
    if status != 200 or not isinstance(value.get("items"), list):
        raise AcceptanceError(f"case projection query failed with HTTP {status}")
    matches = [item for item in value["items"] if isinstance(item, dict) and (item.get("payload") or {}).get("external_key") == external_key]
    if len(matches) > 1:
        raise AcceptanceError("multiple cases found for unique external_key")
    return matches[0] if matches else None


def run(cfg: Config, cleanup: bool, confirm_cleanup: bool) -> dict:
    if cleanup and not confirm_cleanup:
        raise AcceptanceError("cleanup requires --cleanup --confirm-cleanup")
    health(cfg)
    payload = marker(cfg)
    first_status, first = create(cfg, payload)
    if first_status < 200 or first_status >= 300:
        raise AcceptanceError(f"initial create not accepted: HTTP {first_status}")
    deadline = time.monotonic() + cfg.timeout
    case = None
    while time.monotonic() < deadline:
        case = find_case(cfg, payload["external_key"])
        if case:
            break
        time.sleep(cfg.poll_seconds)
    if not case:
        raise AcceptanceError("receipt/projection not observed before bounded timeout")
    second_status, second = create(cfg, payload)
    if second_status < 200 or second_status >= 300:
        raise AcceptanceError(f"idempotent repeat failed: HTTP {second_status}")
    repeat_case = find_case(cfg, payload["external_key"])
    if not repeat_case or repeat_case.get("id") != case.get("id"):
        raise AcceptanceError("idempotency failed: repeat produced a different/missing case")
    result = {"status": "PASS", "run_id": cfg.run_id, "alert_id": cfg.alert_id,
              "external_key": payload["external_key"], "first_http": first_status,
              "repeat_http": second_status, "case_id_present": bool(case.get("id")),
              "same_case_on_repeat": True, "unknown_never_retried": True}
    if cleanup:
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id:
            raise AcceptanceError("cleanup requested but projected case id is missing")
        status, _ = _request(cfg, "DELETE", f"{cfg.api_base}/api/workspaces/{cfg.workspace}/cases/{case_id}", timeout=15)
        result["cleanup_http"] = status
        if status not in (200, 202, 204, 404):
            raise AcceptanceError(f"cleanup failed with HTTP {status}")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cleanup", action="store_true", help="delete only the uniquely marked case")
    parser.add_argument("--confirm-cleanup", action="store_true", help="required acknowledgement for cleanup")
    args = parser.parse_args(argv)
    try:
        result = run(load_config(), args.cleanup, args.confirm_cleanup)
    except AcceptanceError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
