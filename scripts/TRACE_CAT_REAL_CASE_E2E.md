# 隔离 Tracecat 真实案例投递 E2E 验收

脚本：`scripts/tracecat_real_case_e2e.py`

仅在用户已提供**专用隔离 Tracecat workspace/API token**，并确认该 workspace 可销毁时执行。脚本不会读取 `.env`，不会访问 PostgreSQL；所有配置必须显式通过环境变量提供：

- `TRACECAT_API_BASE_URL`
- `TRACECAT_WORKSPACE_ID`
- `TRACECAT_API_TOKEN`
- `TRACECAT_WEBHOOK_URL`
- `TRACECAT_WEBHOOK_KEY`
- `TRACECAT_WORKFLOW_ID`
- 可选：`TRACECAT_E2E_TIMEOUT`（默认 90 秒）、`TRACECAT_E2E_POLL_SECONDS`（默认 2 秒）

脚本会拒绝疑似 runtime/production 目标（包括 `threathunter-postgres`、`postgres-1`、`runtime`、`production` 和 `.env` 标记），生成唯一 `run_id`/`alert_id`/`external_key`，先检查 `/api/health`，再执行一次 webhook 创建，轮询有界时间内的 case projection，并以相同幂等键重复请求验证同一 case。任何传输不确定结果都输出 `UNKNOWN` 并且不自动重发。

默认不删除 workspace 对象。只有明确执行 `--cleanup --confirm-cleanup` 时，才尝试删除本次唯一标记的 case；删除前请人工确认 workspace 专用且可销毁。

离线预检：

```sh
python3 -m py_compile scripts/tracecat_real_case_e2e.py
python3 scripts/tracecat_real_case_e2e.py
```

最后一条在缺少环境变量时应安全输出 `BLOCKED`，不得发出网络请求。