// HTTP adapter consumes the backend-owned generated contract. No runtime fixtures.
import type {Entity as GeneratedEntity, Relation, GraphResult as GeneratedGraph} from '../../contracts/generated/types';
export type {EvidenceRef,Provenance,Alert,Entity,Readiness,Dependency,Envelope} from '../../contracts/generated/types';
export type Json = null | boolean | number | string | Json[] | {[key:string]:Json};
export type GraphNode=GeneratedEntity;
export type GraphEdge=Relation;
export type GraphResult=GeneratedGraph;
export interface CaseProjectionFields {
  status:'open'|'closed'|'investigating'|null;
  priority:'unknown'|'low'|'medium'|'high'|'critical'|null;
  severity:'unknown'|'informational'|'low'|'medium'|'high'|'critical'|'fatal'|null;
  verdict:'unknown'|'benign'|'suspicious'|'malicious'|null;
  assignee_id:string|null;
  updated_at:string|null;
}
// Frozen G5 spec 3.1; intentionally not written into generated contracts.
export interface CaseLink {
  alert_id:string;
  sync_state:'pending'|'workflow_started'|'awaiting_receipt'|'linked'|'outcome_unknown'|'reconciling'|'conflict'|'blocked'|null;
  tracecat_case_id:string|null;
  tracecat_case_short_id:string|null;
  tracecat_case_url:string|null;
  projection:CaseProjectionFields|null;
  observed_at:string|null;
  stale:boolean;
  delivery_id:string|null;
  workflow_id:string|null;
  workflow_revision:string|null;
  workflow_execution_id:string|null;
  last_attempt_at:string|null;
  attempts:number;
  can_retry:boolean;
  error_code:'AUTH_FAILED'|'TIMEOUT'|'CONFLICT'|'UNKNOWN'|null;
  error_detail:string|null;
}
export interface AIAnalysis {
  severity:string;
  attack_type:string;
  iocs:string[];
  recommendations:string[];
  risk_score:number;
  analysis_summary:string;
}
export interface TracecatCase {
  case_id:string;
  title:string;
  ai_analysis:AIAnalysis|null;
  case_url:string;
}
export type CaseOperation={job_id:string;delivery_id:string;alert_id:string;sync_state:CaseLink['sync_state'];created_at:string;operation:'ensure'|'refresh'};
export interface Timeline {buckets:{start:string;count:number;provenance_kind:string}[];applied_bounds:Json}
export interface ScenarioRun {run_id:string;source:string;fixture_id:string;fixture_version:string;manifest:Json;created_at:string}
export interface Skill {skill_id:string;name?:string;title?:string;revision:string;approval_state?:string;[key:string]:unknown}
export interface Investigation {run_id?:string;investigation_id?:string;state:string;claims?:Json;tool_receipts?:Json;model_receipts?:Json;[key:string]:unknown}
export interface Session {caller:string;role:string;sources:string[];csrf_token?:string;mode?:string;auto_signed_in?:boolean}
export class ApiError extends Error {constructor(public status:number,public code:string, message:string,public requestId?:string){super(message)}}
let csrfToken='';
export const setCsrfToken=(value:string)=>{csrfToken=value};
export const hasCsrfToken=()=>!!csrfToken;
// Companion cookie mirrors the login csrf_token; secrets stay in memory for request signing.
export function readCsrfCookie(){const entry=document.cookie.split('; ').find(part=>part.startsWith('th_csrf='));if(!entry)return '';try{return decodeURIComponent(entry.slice('th_csrf='.length))}catch{return ''}}
export const clearCsrfCookie=()=>{document.cookie='th_csrf=; Path=/; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT; SameSite=Strict'};
export async function request<T>(path:string, init?:RequestInit):Promise<import('../../contracts/generated/types').Envelope<T>> {
  let response:Response;
  try {response=await fetch(path,{credentials:'same-origin',...init,headers:{Accept:'application/json',...(init?.body?{'Content-Type':'application/json'}:{}),...(init?.method&&init.method!=='GET'&&csrfToken?{'X-CSRF-Token':csrfToken}:{}),...init?.headers}})} catch {throw new ApiError(0,'CONNECTION_UNAVAILABLE','The local API cannot be reached. Check the service and try again.')}
  const payload=await response.json().catch(()=>null);
  if(!response.ok) throw new ApiError(response.status,payload?.code??'REQUEST_FAILED',payload?.detail??`Request failed (${response.status}).`,payload?.request_id);
  if(!payload || !('data' in payload)) throw new ApiError(response.status,'INVALID_RESPONSE','The service returned an unsupported response format.');
  return payload;
}
export const get = <T,>(path:string,signal?:AbortSignal)=>request<T>(path,{signal});
export interface PostOptions {idempotencyKey?:string;signal?:AbortSignal}
export const post = <T,>(path:string,body:unknown,options:PostOptions={})=>request<T>(path,{method:'POST',signal:options.signal,headers:{'Idempotency-Key':options.idempotencyKey??crypto.randomUUID()},body:JSON.stringify(body)});
// One idempotency key is bound to one alert + operation for its retry lifetime.
const caseKeys=new Map<string,string>();
export function caseKey(alertId:string,operation:'ensure'|'refresh'){
  const id=`${alertId}:${operation}`;
  let key=caseKeys.get(id);
  if(!key){key=crypto.randomUUID();caseKeys.set(id,key)}
  return key;
}
export const resetCaseKey=(alertId:string,operation:'ensure'|'refresh')=>{caseKeys.delete(`${alertId}:${operation}`)};
export const resetAllCaseKeys=()=>{caseKeys.clear()};
export const caseEnsure=(alertId:string,signal?:AbortSignal)=>post<CaseOperation>(`/api/v1/alerts/${encodeURIComponent(alertId)}/case-ensure`,{},{idempotencyKey:caseKey(alertId,'ensure'),signal});
export const caseRefresh=(alertId:string,signal?:AbortSignal)=>post<CaseOperation>(`/api/v1/alerts/${encodeURIComponent(alertId)}/case-refresh`,{},{idempotencyKey:caseKey(alertId,'refresh'),signal});
export const getTracecatCase=(caseId:string,signal?:AbortSignal)=>get<TracecatCase>(`/api/v1/tracecat/cases/${encodeURIComponent(caseId)}`,signal);
export interface ScenarioRunStatus {run_id:string;fixture_id:string;source:string;manifest:{expected_alerts?:number;generated?:number};job_state:string;job_created_at:string;job_updated_at:string;job_error_code?:string|null}
export interface ScenarioRunAccepted {job_id:string;run_id:string;source:string;manifest:{expected_alerts?:number;generated?:number}}
export const createScenarioRun=(fixtureId:'A'|'B'|'C',runId:string,seed:number)=>post<ScenarioRunAccepted>('/api/v1/scenario-runs',{fixture_id:fixtureId,fixture_version:'1.0',run_id:runId,seed},{idempotencyKey:`scenario:${runId}`});
export const getScenarioRunStatus=(runId:string,signal?:AbortSignal)=>get<ScenarioRunStatus>(`/api/v1/scenario-runs/${encodeURIComponent(runId)}`,signal);
export function scopeQuery(sources:string,from:string,to:string){const q=new URLSearchParams({from:new Date(from).toISOString(),to:new Date(to).toISOString()});sources.split(',').map(s=>s.trim()).filter(Boolean).forEach(s=>q.append('source',s));return q}
export function safeCaseUrl(value:string|null){if(!value)return null;try{const u=new URL(value);return ['http:','https:'].includes(u.protocol)&&!u.username&&!u.password?u.href:null}catch{return null}}
