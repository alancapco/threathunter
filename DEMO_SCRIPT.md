# ThreatHunter End-to-End Demo Script

**环境：** Local lab deployment  
**时长：** ~10分钟  
**前置条件：** 所有服务running (PostgreSQL, Backend, Tracecat, Frontend)

---

## 准备阶段（1分钟）

### 检查服务状态
```bash
# 1. 验证PostgreSQL
docker ps --filter name=threathunter-postgres-1 --format '{{.Status}}'
# 预期：Up X hours (healthy)

# 2. 验证Tracecat
docker ps --filter label=com.docker.compose.project=threathunter-tracecat | wc -l
# 预期：17+ containers

# 3. 验证Backend API
curl -s http://127.0.0.1:8088/health/live | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['state'])"
# 预期：live
```

### 获取访问凭据
```bash
# Frontend URL: http://127.0.0.1:5178
# 或如果API直接serve: http://127.0.0.1:8088

# 获取operator凭据（内部使用，不展示给观众）
RUNTIME=/Users/alanyoung/Orico/code/capco/threathunter/backend/.runtime.json
python3 -c "import json; op=json.load(open('$RUNTIME'))['operator']; print(f\"Username: {op['username']}\nPassword: (hidden)\")"
```

---

## Demo Step 1: 系统Readiness（2分钟）

**场景说明：** 展示evidence-first理念——在信任任何结果前，先验证数据来源和组件状态。

### 操作步骤
1. 打开浏览器访问 `http://127.0.0.1:8088/health/ready`（需Bearer token）
2. 或通过CLI：
```bash
TOKEN=$(python3 -c "import json; creds=json.load(open('$RUNTIME'))['credentials']; print([k for k,v in creds.items() if v['role']=='operator'][0])")
curl -s http://127.0.0.1:8088/health/ready -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

### 预期展示内容
```json
{
  "state": "ready",
  "mode": "single-operator-local-lab",
  "dependencies": [
    {"id": "postgresql", "state": "ready"},
    {"id": "intake", "state": "ready"},
    {"id": "detector", "state": "ready"},
    {"id": "tracecat", "state": "unavailable", "reason": "Real integration pending verification"},
    {"id": "model", "state": "disabled", "reason": "No approved integration enabled"}
  ],
  "capabilities": {
    "intake": true,
    "deterministic_detection": true,
    "tracecat": false,
    "model": false,
    "response": false
  }
}
```

**关键讲解点：**
- ✓ PostgreSQL ready：事件存储可用
- ✓ Detector ready：确定性检测规则运行中
- ⚠ Tracecat unavailable：显示真实状态（非假装可用）
- ⚠ Model disabled：无approved endpoint时诚实标记disabled

---

## Demo Step 2: Alert查询与检查（3分钟）

**场景说明：** 查询已检测到的suspicious patterns，检查rule reasoning和evidence。

### 查询Alerts
```bash
# 获取最近的alerts
curl -s "http://127.0.0.1:8088/api/v1/alerts?source=replay:A:*&from=2026-12-20T00:00:00Z&to=2026-12-22T00:00:00Z&limit=5" \
  -H "Authorization: Bearer $TOKEN" | python3 -c "
import sys,json
alerts = json.load(sys.stdin)['data']
for a in alerts:
    print(f\"Alert: {a['alert_id'][:8]}...\")
    print(f\"  Rule: {a['rule_id']} v{a['rule_version']}\")
    print(f\"  Source: {a['source']}\")
    print(f\"  Reason: {a['reason']['failure_count']} failures, {a['reason']['read_count']} reads\")
    print(f\"  Evidence refs: {len(a['evidence_refs'])}\")
    print()
"
```

### 预期输出示例
```
Alert: 2774274e...
  Rule: repeated_login_session_reads v1
  Source: replay:fence:8e882877-...
  Reason: 5 failures, 20 reads
  Evidence refs: 26
```

### 检查单个Alert详情
```bash
# 使用实际alert_id
ALERT_ID="2774274e-c1f7-4f1d-a416-f0c76d9b7d8f"
curl -s "http://127.0.0.1:8088/api/v1/alerts/$ALERT_ID" \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

**关键讲解点：**
- Alert包含rule_id/rule_version（可追溯的检测逻辑）
- Reason显示匹配的具体模式（5次失败+20次读取）
- Evidence_refs指向实际事件（非生成的假数据）
- Provenance标记为synthetic_replay（诚实来源）

---

## Demo Step 3: Evidence检查（2分钟）

**场景说明：** 深入检查alert背后的原始证据，验证composite locator唯一性。

### 检查Evidence
```bash
# 从alert获取第一个evidence ref
EVIDENCE=$(curl -s "http://127.0.0.1:8088/api/v1/alerts/$ALERT_ID" -H "Authorization: Bearer $TOKEN" | \
  python3 -c "import sys,json; refs=json.load(sys.stdin)['data']['evidence_refs']; print(f\"{refs[0]['event_id']}?event_time={refs[0]['event_time']}\")")

EVENT_ID=$(echo $EVIDENCE | cut -d'?' -f1)
EVENT_TIME=$(echo $EVIDENCE | cut -d'=' -f2)

# 获取evidence详情（需要composite locator: event_id + event_time）
curl -s "http://127.0.0.1:8088/api/v1/evidence/$EVENT_ID?event_time=$EVENT_TIME" \
  -H "Authorization: Bearer $TOKEN" | python3 -c "
import sys,json
ev = json.load(sys.stdin)['data']
print(f\"Event Type: {ev['event_type']}\")
print(f\"Outcome: {ev.get('outcome')}\")
print(f\"Principal: {ev.get('principal',{}).get('display_name')}\")
print(f\"Provenance: {ev['provenance']['kind']}\")
print(f\"Source: {ev['source']}\")
"
```

**关键讲解点：**
- Composite locator (event_id + event_time) 确保唯一性
- Provenance记录完整（kind, scenario_id, run_id）
- 可审计：每次evidence打开都记录audit log

---

## Demo Step 4: Investigation Graph（3分钟）

**场景说明：** 使用关系图谱调查attack pattern，查看user→session→application→file关系链。

### 获取Entities
```bash
# 从alert的source获取entities
SOURCE=$(curl -s "http://127.0.0.1:8088/api/v1/alerts/$ALERT_ID" -H "Authorization: Bearer $TOKEN" | \
  python3 -c "import sys,json; print(json.load(sys.stdin)['data']['source'])")

curl -s "http://127.0.0.1:8088/api/v1/entities?source=$SOURCE&from=2026-12-20T00:00:00Z&to=2026-12-22T00:00:00Z" \
  -H "Authorization: Bearer $TOKEN" | python3 -c "
import sys,json
entities = json.load(sys.stdin)['data']
print(f\"Total entities: {len(entities)}\")
for e in entities[:5]:
    print(f\"  {e['entity_type']}: {e.get('display_name') or e['external_id']}\")
"
```

### 查询Graph
```bash
# 获取第一个entity_id作为root
ROOT_ENTITY=$(curl -s "http://127.0.0.1:8088/api/v1/entities?source=$SOURCE&from=2026-12-20T00:00:00Z&to=2026-12-22T00:00:00Z" \
  -H "Authorization: Bearer $TOKEN" | python3 -c "import sys,json; print(json.load(sys.stdin)['data'][0]['entity_id'])")

# 执行graph query
curl -s -X POST "http://127.0.0.1:8088/api/v1/graph/query" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{
    \"sources\": [\"$SOURCE\"],
    \"from\": \"2026-12-20T00:00:00Z\",
    \"to\": \"2026-12-22T00:00:00Z\",
    \"depth\": 2,
    \"max_nodes\": 50,
    \"max_edges\": 100,
    \"assertion_types\": [\"observed\", \"rule_derived\"],
    \"roots\": [\"$ROOT_ENTITY\"]
  }" | python3 -c "
import sys,json
graph = json.load(sys.stdin)['data']
print(f\"Nodes: {len(graph['nodes'])}\")
print(f\"Edges: {len(graph['edges'])}\")
print(f\"Truncated: {graph['truncated']}\")
print(f\"\\nNode types:\")
types = {}
for n in graph['nodes']:
    types[n['entity_type']] = types.get(n['entity_type'], 0) + 1
for t, c in types.items():
    print(f\"  {t}: {c}\")
"
```

**关键讲解点：**
- Graph bounded by source/time scope（防止跨source推断）
- 显示observed关系（真实事件证据）
- 每条edge都可追溯到evidence_refs
- Truncation明确标记（max_nodes=50, max_edges=100）

---

## Demo Step 5: Tracecat Case Integration（2分钟）

**场景说明：** 展示alert与Tracecat case的真实关联（G5验收已通过）。

### 查询Case Link
```bash
curl -s "http://127.0.0.1:8088/api/v1/alerts/$ALERT_ID/case-link" \
  -H "Authorization: Bearer $TOKEN" | python3 -c "
import sys,json
case = json.load(sys.stdin)['data']
print(f\"Sync State: {case['sync_state']}\")
print(f\"Case ID: {case.get('tracecat_case_id', 'None')}\")
print(f\"Case URL: {case.get('tracecat_case_url', 'None')}\")
print(f\"Reason: {case.get('reason', 'None')}\")
print(f\"Authority: {case['authority']}\")
"
```

### 预期输出（已linked alert）
```
Sync State: linked
Case ID: labelled-repository-test-f5a71008-39f4-4d21-8495-d8f9c9feada2
Case URL: None
Reason: 
Authority: Tracecat
```

### 检查Delivery记录
```bash
docker exec threathunter-postgres-1 psql -U soc_admin -d soc -c \
  "SELECT delivery_id, state, case_id, workflow_id FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID'"
```

**关键讲解点：**
- sync_state=linked：真实集成成功
- case_id来自Tracecat实际响应（非fabricated）
- Authority=Tracecat：明确Tracecat是case master
- sync_state=outcome_unknown时诚实显示transport失败

---

## Demo Step 6: Timeline活动分析（1分钟）

**场景说明：** 时间线视图显示attack pattern的时间分布。

### 查询Timeline
```bash
curl -s "http://127.0.0.1:8088/api/v1/timeline?source=$SOURCE&from=2026-12-20T00:00:00Z&to=2026-12-22T00:00:00Z&interval=minute" \
  -H "Authorization: Bearer $TOKEN" | python3 -c "
import sys,json
timeline = json.load(sys.stdin)['data']
buckets = timeline['buckets']
total = sum(b['count'] for b in buckets)
print(f\"Total events: {total}\")
print(f\"Time buckets: {len(buckets)}\")
print(f\"\\nTop 5 active periods:\")
for b in sorted(buckets, key=lambda x: x['count'], reverse=True)[:5]:
    print(f\"  {b['start']}: {b['count']} events ({b.get('provenance_kind')})\")
"
```

**关键讲解点：**
- 时间bucket按minute/hour聚合
- 显示provenance_kind（synthetic_replay vs sandbox_observed）
- 总event count与database一致（非随机生成）

---

## 总结与Q&A（1分钟）

### 已展示的关键能力
1. ✅ **Evidence-first**: Readiness明确显示组件状态（ready/unavailable/disabled）
2. ✅ **Deterministic Detection**: Rule-based alerts with traceable reasoning
3. ✅ **Composite Locator**: event_id + event_time确保唯一性
4. ✅ **Bounded Investigation**: Source-scoped graph/timeline queries
5. ✅ **Real Integration**: Tracecat case association (G5 passed)
6. ✅ **Honest Labels**: Synthetic replay明确标记，unavailable诚实显示

### 未演示（按设计disabled）
- ❌ Model assistance: 无approved endpoint时正确disabled
- ❌ Response actions: Phase 1仅read-only
- ❌ Production data: 仅synthetic/sandbox数据

### 数据规模（当前deployment）
- Alerts: 208
- Events: 52,991
- Entities: 102,092
- Relations: 101,963
- Deliveries: 152 (25 linked, 27 outcome_unknown, 50 blocked)

---

## Troubleshooting

### API不响应
```bash
# 检查backend进程
lsof -i :8088
# 重启API（如需要）
cd /Users/alanyoung/Orico/code/capco/threathunter/backend
.venv/bin/python run.py api
```

### Tracecat unavailable
```bash
# 检查容器状态
docker ps --filter label=com.docker.compose.project=threathunter-tracecat
# 检查API健康
curl http://127.0.0.1:8089/api/health
```

### 无alert数据
```bash
# 检查scenario runs
docker exec threathunter-postgres-1 psql -U soc_admin -d soc -c \
  "SELECT COUNT(*) FROM soc.scenario_runs"
# 如需重新生成，运行fixture scenario
```

---

**Demo完成。** 所有展示的功能均已通过G0-G5独立验收。
