#!/usr/bin/env bash
# Rewrite Antigravity run_command tool calls through rtk for compact output
set -uo pipefail

# Allow opting out per shell or session
if [ "${RTK_DISABLED:-0}" = "1" ]; then
  echo '{}'
  exit 0
fi

# Append common user-local install directories when HOME is available
if [ -n "${HOME:-}" ]; then
  export PATH="${PATH:+${PATH}:}$HOME/.local/bin:$HOME/.cargo/bin"
fi

# Fail open when jq or rtk is unavailable
if ! command -v jq >/dev/null 2>&1 || ! command -v rtk >/dev/null 2>&1; then
  echo '{}'
  exit 0
fi

# Read the PreToolUse payload and extract a string CommandLine
input=$(cat)
cmd=$(
  printf '%s' "$input" | jq -r '
    if type == "object" then
      (.toolCall | objects | .args | objects | .CommandLine | strings) // empty
    else
      empty
    end
  ' 2>/dev/null
) || {
  echo '{}'
  exit 0
}

# Skip empty, whitespace-only, or already-prefixed rtk commands
if [[ "$cmd" =~ ^[[:space:]]*$ ]] || [[ "$cmd" =~ ^[[:space:]]*rtk([[:space:]]|$) ]]; then
  echo '{}'
  exit 0
fi

# Delegate rewriting to rtk, accepting exit code 0 (allow) and 3 (advisory rewrite)
rc=0
rewritten=$(rtk rewrite -- "$cmd" 2>/dev/null) || rc=$?

# Pass through unsupported commands, deny rules (exit 2), or unexpected failures
if [ "$rc" -ne 0 ] && [ "$rc" -ne 3 ]; then
  echo '{}'
  exit 0
fi

# Skip overwriting when the rewrite is empty or identical to the original
if [ -z "$rewritten" ] || [ "$rewritten" = "$cmd" ]; then
  echo '{}'
  exit 0
fi

# Emit strict protojson matching Antigravity's PreToolUse contract
jq -n --arg cmd "$rewritten" '{decision: "allow", overwrite: {CommandLine: $cmd}}'
