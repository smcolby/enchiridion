// Rewrite pi bash tool calls through `rtk rewrite` for compact output
// Requires `rtk` >= 0.23.0 in PATH
//
// Exit code contract for `rtk rewrite`:
//   0 + stdout  Rewrite found, mutate command
//   1           No RTK equivalent, pass through unchanged
//   2           Deny rule matched, pass through unchanged
//   3 + stdout  Advisory rewrite, mutate command

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent"
import { isToolCallEventType } from "@earendil-works/pi-coding-agent"

const REWRITE_TIMEOUT_MS = 2_000
const MIN_SUPPORTED_RTK_MINOR = 23

// Parse an X.Y.Z semver string into numeric components
function parseSemver(raw: string): [number, number, number] | null {
  const m = raw.trim().match(/(\d+)\.(\d+)\.(\d+)/)
  if (!m) return null
  return [parseInt(m[1], 10), parseInt(m[2], 10), parseInt(m[3], 10)]
}

// Call `rtk rewrite` and return the rewritten command or null on pass-through
async function rewriteCommand(
  pi: ExtensionAPI,
  cmd: string,
  signal?: AbortSignal
): Promise<string | null> {
  const result = await pi.exec("rtk", ["rewrite", "--", cmd], {
    timeout: REWRITE_TIMEOUT_MS,
    signal,
  })
  if (result.killed) return null
  if (result.code !== 0 && result.code !== 3) return null
  return result.stdout.trim() || null
}

export default async function (pi: ExtensionAPI) {
  // Probe the installed rtk binary at load time and disable when missing or timed out
  let ver
  try {
    ver = await pi.exec("rtk", ["--version"], { timeout: REWRITE_TIMEOUT_MS })
  } catch {
    console.warn("[rtk] rtk binary not found in PATH; extension disabled")
    return
  }
  if (ver.killed || ver.code !== 0) {
    console.warn("[rtk] rtk version probe failed; extension disabled")
    return
  }

  // Require an rtk semver banner and version >= 0.23.0 (when `rtk rewrite` was added)
  const trimmedVersion = ver.stdout.trim()
  const parsed = /^rtk\s+/i.test(trimmedVersion)
    ? parseSemver(trimmedVersion.replace(/^rtk\s+/i, ""))
    : null
  if (!parsed) {
    console.warn(`[rtk] unexpected rtk --version output (${trimmedVersion}); extension disabled`)
    return
  }
  const [major, minor] = parsed
  if (major === 0 && minor < MIN_SUPPORTED_RTK_MINOR) {
    console.warn(`[rtk] rtk ${trimmedVersion} is too old (need >= 0.23.0); extension disabled`)
    return
  }

  pi.on("tool_call", async (event, ctx) => {
    try {
      if (!isToolCallEventType("bash", event)) return

      const cmd = event.input.command
      if (typeof cmd !== "string" || cmd.trim() === "") return

      if (/^\s*rtk(?:\s|$)/.test(cmd)) return
      if (process.env.RTK_DISABLED === "1") return

      // Delegate command rewriting to rtk
      const rewritten = await rewriteCommand(pi, cmd, ctx.signal)
      if (rewritten && rewritten !== cmd.trim()) {
        event.input.command = rewritten
      }
    }
    // Fail open on unexpected errors so shell commands still run
    catch (err) {
      console.warn("[rtk] unexpected error in tool_call handler; passing through command", err)
      return
    }
  })
}
