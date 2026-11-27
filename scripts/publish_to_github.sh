#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .git ] || git init -q -b main
git add -A
git commit -q -m "LangGraph support agent with its own MCP server: human approval for refunds, idempotent writes, injection tests" || true
gh repo view sn77mrk/langgraph-mcp-agent >/dev/null 2>&1 || gh repo create sn77mrk/langgraph-mcp-agent --public --source=. --remote=origin --description "LangGraph agent + own MCP server (stdio): tool allow-list, human approval for money movement, idempotent writes, prompt-injection tests"
git remote get-url origin >/dev/null 2>&1 || git remote add origin https://github.com/sn77mrk/langgraph-mcp-agent.git
git push -u origin main
