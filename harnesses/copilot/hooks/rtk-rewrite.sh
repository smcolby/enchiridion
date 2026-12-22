#!/usr/bin/env bash
# Delegate Copilot CLI preToolUse payloads to rtk while failing open when unavailable
set -uo pipefail

# Allow opting out per shell or session
if [ "${RTK_DISABLED:-0}" = "1" ]; then
  exit 0
fi

# Append common user-local install directories when HOME is available
if [ -n "${HOME:-}" ]; then
  export PATH="${PATH:+${PATH}:}$HOME/.local/bin:$HOME/.cargo/bin"
fi

# Fail open when rtk is unavailable because Copilot CLI denies on nonzero hook exits
if ! command -v rtk >/dev/null 2>&1; then
  exit 0
fi

# Run the native Copilot hook processor and fail open on runtime errors
rtk hook copilot || exit 0
