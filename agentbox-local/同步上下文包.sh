#!/bin/bash
# 把 ../上下文包 复制进托管层（docker 挂载不跟随指向外面的软链，所以用复制）。改了 AGENTS.md、skill 或子任务定义后跑一次，再重启容器。
set -euo pipefail
cd "$(dirname "$0")"
SRC=../上下文包
cp "$SRC/AGENTS.md" claude/CLAUDE.md
rm -rf claude/.claude/skills && mkdir -p claude/.claude/skills
for d in "$SRC"/skills/*/; do
  n=$(basename "$d"); [ -f "$d/SKILL.md" ] || { echo "跳过 $n（没有 SKILL.md）"; continue; }
  cp -R "$d" "claude/.claude/skills/$n"
done
rm -rf claude/.claude/agents && mkdir -p claude/.claude/agents
cp "$SRC"/agents/*.md claude/.claude/agents/
chmod -R a+rX claude
echo "已同步：CLAUDE.md + $(ls claude/.claude/skills | wc -l | tr -d ' ') 个 skill + $(ls claude/.claude/agents | wc -l | tr -d ' ') 个子任务定义"
