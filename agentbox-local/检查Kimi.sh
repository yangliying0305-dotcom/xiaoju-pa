#!/bin/bash
# 启动容器前先确认地址和 key 对得上：地址或 key 错了，Claude Code 会一直卡住而不是报错。
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./env; set +a
MODEL="${ANTHROPIC_MODEL:-}"
case "$MODEL$ANTHROPIC_AUTH_TOKEN" in *在这里*|"") echo "❌ env 里的 key 或模型名还没填"; exit 1;; esac
echo "请求 ${ANTHROPIC_BASE_URL}/v1/messages ，模型 ${MODEL} ……"
code=$(curl -sS -o /tmp/kimi-check.json -w '%{http_code}' --max-time 60 \
  "${ANTHROPIC_BASE_URL}/v1/messages" \
  -H "x-api-key: ${ANTHROPIC_AUTH_TOKEN}" -H "Authorization: Bearer ${ANTHROPIC_AUTH_TOKEN}" \
  -H "anthropic-version: 2023-06-01" -H "content-type: application/json" \
  -d "{\"model\":\"${MODEL}\",\"max_tokens\":50,\"messages\":[{\"role\":\"user\",\"content\":\"回一个字：通\"}]}")
echo "HTTP ${code}"; head -c 400 /tmp/kimi-check.json; echo
[ "$code" = 200 ] && echo "✅ 地址和 key 能用" || echo "❌ 没通：看上面的报错，多半是 key、地址或模型名不对"
