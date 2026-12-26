"""Kaggle Cybersecurity Threat Detection Logs adapter for ThreatHunter.

Dataset: https://www.kaggle.com/datasets/aryan208/cybersecurity-threat-detection-logs
Columns: timestamp, source_ip, dest_ip, protocol, action, threat_label, log_type, 
         bytes_transferred, user_agent, request_path

Maps external firewall/IDS/application logs to ThreatHunter EventInput schema.
"""
import csv
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import httpx


def parse_timestamp(raw: str) -> datetime:
    """Parse Kaggle timestamp format to UTC datetime."""
    # Kaggle format appears to be "2024-01-01" based on the data description
    # Actual format may vary; adjust as needed
    try:
        dt = datetime.strptime(raw, "%Y-%m-%d")
        return dt.replace(tzinfo=timezone.utc)
    except ValueError:
        # Try with time if format includes it
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt


def infer_event_type(row: dict) -> str | None:
    """Infer ThreatHunter event_type from Kaggle log fields.
    
    Returns None if no suitable mapping exists.
    """
    path = row.get('request_path', '').lower()
    log_type = row.get('log_type', '').lower()
    
    # Login attempts: /login paths or authentication-related
    if '/login' in path or '/auth' in path or '/signin' in path:
        return 'auth.login'
    
    # File reads: application logs with file-like paths
    if log_type == 'application' and ('/' in path or '.' in path):
        # Heuristic: treat non-login application paths as file reads
        if path and path not in ['/', '/health', '/status']:
            return 'file.read'
    
    # For now, only map what we can confidently infer
    # Remaining events would need schema extension or be filtered
    return None


def kaggle_to_event(row: dict, run_id: uuid.UUID, row_index: int) -> dict | None:
    """Convert one Kaggle row to ThreatHunter EventInput dict.
    
    Returns None if the row cannot be mapped to a supported event type.
    """
    event_type = infer_event_type(row)
    if not event_type:
        return None
    
    event_time = parse_timestamp(row['timestamp'])
    source_ip = row['source_ip']
    
    # Base event structure
    event = {
        'source': 'replay:kaggle-cyber',
        'source_event_id': f"kaggle-{row_index}",
        'event_time': event_time.isoformat(),
        'event_type': event_type,
        'schema_version': '1.0',
        'parser_version': 'kaggle-adapter-1.0',
        'provenance': {
            'kind': 'synthetic_replay',
            'scenario_id': 'kaggle-threat-logs',
            'run_id': str(run_id),
            'fixture_version': '1.0'
        },
        'principal': {
            'type': 'principal',
            'external_id': source_ip,
            'display_name': source_ip
        },
        'outcome': 'success' if row['action'] == 'allowed' else 'failure',
        'payload': {
            'dest_ip': row['dest_ip'],
            'protocol': row['protocol'],
            'threat_label': row['threat_label'],
            'log_type': row['log_type'],
            'bytes_transferred': int(row['bytes_transferred']),
            'user_agent': row.get('user_agent', ''),
            'request_path': row.get('request_path', '')
        }
    }
    
    # Add session for file reads
    if event_type == 'file.read':
        # Generate deterministic session ID from source_ip and time window
        session_key = f"{source_ip}-{event_time.strftime('%Y%m%d%H')}"
        event['session'] = {'external_id': session_key}
        event['object'] = {
            'type': 'file',
            'external_id': row.get('request_path', '/unknown'),
            'display_name': row.get('request_path', '/unknown')
        }
    
    return event


def stream_kaggle_csv(csv_path: Path) -> Iterator[dict]:
    """Stream CSV rows as dicts."""
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            yield row


def ingest_batch(api_base: str, batch: list[dict], tokens: dict) -> dict:
    """Submit one batch to ThreatHunter ingest API."""
    batch_id = uuid.uuid4()
    payload = {
        'schema_version': '1.0',
        'batch_id': str(batch_id),
        'records': batch
    }
    
    response = httpx.post(
        f"{api_base}/api/v1/ingest/batches",
        json=payload,
        headers={
            'Authorization': f"Bearer {tokens['intake']}",
            'Idempotency-Key': str(batch_id),
            'Content-Type': 'application/json'
        },
        timeout=30.0
    )
    response.raise_for_status()
    return response.json()


def main():
    if len(sys.argv) < 2:
        print("Usage: python kaggle_adapter.py <kaggle_csv_path> [--api-base http://127.0.0.1:8088] [--batch-size 500] [--limit 10000]")
        print("\nEnvironment variables:")
        print("  INTAKE_TOKEN: Bearer token for /api/v1/ingest/batches")
        sys.exit(1)
    
    csv_path = Path(sys.argv[1])
    api_base = "http://127.0.0.1:8088"
    batch_size = 500
    limit = None
    
    # Parse optional args
    for i, arg in enumerate(sys.argv[2:], start=2):
        if arg == '--api-base' and i+1 < len(sys.argv):
            api_base = sys.argv[i+1]
        elif arg == '--batch-size' and i+1 < len(sys.argv):
            batch_size = int(sys.argv[i+1])
        elif arg == '--limit' and i+1 < len(sys.argv):
            limit = int(sys.argv[i+1])
    
    import os
    intake_token = os.environ.get('INTAKE_TOKEN')
    if not intake_token:
        print("Error: INTAKE_TOKEN environment variable required")
        sys.exit(1)
    
    tokens = {'intake': intake_token}
    run_id = uuid.uuid4()
    
    print(f"Kaggle → ThreatHunter adapter")
    print(f"CSV: {csv_path}")
    print(f"API: {api_base}")
    print(f"Run ID: {run_id}")
    print(f"Batch size: {batch_size}")
    if limit:
        print(f"Limit: {limit} rows")
    print()
    
    batch = []
    total_rows = 0
    total_mapped = 0
    total_ingested = 0
    total_batches = 0
    
    for row_index, row in enumerate(stream_kaggle_csv(csv_path)):
        total_rows += 1
        
        event = kaggle_to_event(row, run_id, row_index)
        if event:
            batch.append(event)
            total_mapped += 1
        
        if len(batch) >= batch_size:
            try:
                result = ingest_batch(api_base, batch, tokens)
                total_ingested += result['data']['accepted_new']
                total_batches += 1
                print(f"Batch {total_batches}: {result['data']['accepted_new']} accepted, "
                      f"{result['data']['duplicates']} duplicates, "
                      f"{result['data']['rejected']} rejected")
            except Exception as e:
                print(f"Batch {total_batches+1} failed: {e}")
            batch = []
        
        if limit and total_rows >= limit:
            break
    
    # Final partial batch
    if batch:
        try:
            result = ingest_batch(api_base, batch, tokens)
            total_ingested += result['data']['accepted_new']
            total_batches += 1
            print(f"Batch {total_batches}: {result['data']['accepted_new']} accepted, "
                  f"{result['data']['duplicates']} duplicates, "
                  f"{result['data']['rejected']} rejected")
        except Exception as e:
            print(f"Final batch failed: {e}")
    
    print()
    print(f"Summary:")
    print(f"  Total rows read: {total_rows:,}")
    print(f"  Mapped to events: {total_mapped:,} ({100*total_mapped/total_rows if total_rows else 0:.1f}%)")
    print(f"  Successfully ingested: {total_ingested:,}")
    print(f"  Batches sent: {total_batches}")


if __name__ == '__main__':
    main()
