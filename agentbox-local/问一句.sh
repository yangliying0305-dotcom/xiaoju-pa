#!/bin/bash
# 给本地 agentbox 发一个问题（同步模式），只打印回答。用法：./问一句.sh "你的问题"
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./env; set +a
Q="${1:-先用两三句话说说你是谁、能帮顾问做什么。然后用客户卡工具看看我名下的客户，挑一位说说今天该不该联系、为什么。}"
python3 - "$Q" <<'PY' > /tmp/agentbox-req.json
import json,sys; print(json.dumps({"prompt":sys.argv[1],"mode":"sync"},ensure_ascii=False))
PY
curl -sS --max-time 320 http://127.0.0.1:8080/v1/runs \
  -H "Authorization: Bearer ${API_TOKEN}" -H "content-type: application/json" \
  --data-binary @/tmp/agentbox-req.json > /tmp/agentbox-resp.json
python3 - <<'PY'
import json
r=json.load(open('/tmp/agentbox-resp.json'))
d=r.get('data') or {}
print(d.get('result') or json.dumps(r,ensure_ascii=False,indent=2))
u=d.get('usage') or {}
if u: print(f"\n—— 状态 {d.get('status')}，读 {u.get('input_tokens')} / 写 {u.get('output_tokens')} token，会话 {d.get('session_id')}")
PY
