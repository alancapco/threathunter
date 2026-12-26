// Contract values exported by the backend foundation. Evidence uses composite locators.
export type EvidenceRef = {event_time:string;event_id:string};
export type Envelope<T> = {request_id:string;data:T;next_cursor:string|null};
export type Problem = {type:string;title:string;status:number;code:string;detail:string;request_id:string};
export type Provenance = {kind:'synthetic_replay'|'sandbox_observed';scenario_id:string;run_id:string;fixture_version?:string};
export type EventSummary = EvidenceRef & {source:string;source_event_id:string;event_type:string;ingested_at:string;principal_id:string|null;session_id:string|null;provenance:Provenance;outcome:string|null};
export type Entity = {entity_id:string;source:string;entity_type:string;external_id:string;display_name:string|null};
export type Relation = {relation_id:string;source_entity:string;target_entity:string;relation_type:string;assertion_type:'observed'|'rule_derived'|'hypothesis';first_seen:string;last_seen:string;rule_id:string|null;rule_version:string|null;evidence_refs:EvidenceRef[]};
export type Alert = {alert_id:string;source:string;rule_id:string;rule_version:string;successful_login_event_time:string;successful_login_event_id:string;reason:{failure_count:number;read_count:number;window_start:string;window_end:string;benign_context:Record<string,unknown>[];automatic_containment:false;interpretation:string};provenance:Provenance;evidence_refs:EvidenceRef[];created_at:string;updated_at:string};
export type GraphQuery = {sources:string[];from:string;to:string;roots?:string[];depth?:number;max_nodes?:number;max_edges?:number;assertion_types?:string[]};
export type GraphResult = {nodes:Entity[];edges:Relation[];evidence_refs:EvidenceRef[];truncated:boolean;truncation_reasons:string[];applied_bounds:GraphQuery};
export type CaseSyncState = 'pending'|'workflow_started'|'awaiting_receipt'|'linked'|'outcome_unknown'|'reconciling'|'conflict'|'blocked';
export type CaseProjectionView = {status:string|null;priority:string|null;severity:string|null;verdict:string|null;assignee_id:string|null;updated_at:string|null};
// Frozen G5 spec v1.0 section 3.1.
export type CaseLink = {alert_id:string;sync_state:CaseSyncState|null;tracecat_case_id:string|null;tracecat_case_short_id:string|null;tracecat_case_url:string|null;projection:CaseProjectionView|null;observed_at:string|null;stale:boolean;delivery_id:string|null;workflow_id:string|null;workflow_revision:string|null;workflow_execution_id:string|null;last_attempt_at:string|null;attempts:number;can_retry:boolean;error_code:string|null;error_detail:string|null};
export type CaseJobRef = {job_id:string|null;delivery_id:string;alert_id:string;sync_state:CaseSyncState;created_at:string;operation:'ensure'|'refresh'};
export type Dependency = {id:string;state:string;last_success_at:string|null;reason:string|null};
export type Readiness = {state:string;mode:'single-operator-local-lab';checked_at:string;dependencies:Dependency[];capabilities:{intake:boolean;deterministic_detection:boolean;tracecat:boolean;model:boolean;response:boolean};queue:{state:string;count:number}[]};
export type ScenarioRequest = {fixture_id:'A'|'B'|'C';fixture_version:'1.0';run_id:string;seed:number};
