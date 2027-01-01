// Run a wiki repository's tools/health-check.sh on agent_end when working inside a wiki
// Fails open on missing tools, timeouts, or non-wiki directories

import * as fs from "node:fs"
import * as path from "node:path"
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent"

const HEALTH_CHECK_TIMEOUT_MS = 5_000

// Walk upward from startDir to find a wiki root with wiki/, index.md, and tools/health-check.sh
export function findWikiRoot(startDir: string): string | null {
  if (typeof startDir !== "string" || startDir.trim() === "") return null
  let current = path.resolve(startDir)

  while (true) {
    const wikiDir = path.join(current, "wiki")
    const indexFile = path.join(current, "index.md")
    const healthCheck = path.join(current, "tools", "health-check.sh")

    // Check directory and file markers without spawning a subprocess
    try {
      if (
        fs.statSync(wikiDir).isDirectory() &&
        fs.statSync(indexFile).isFile() &&
        fs.statSync(healthCheck).isFile()
      ) {
        return current
      }
    } catch {
      // Missing marker means this directory is not a wiki root
    }

    const parent = path.dirname(current)
    if (parent === current) return null
    current = parent
  }
}

export default function (pi: ExtensionAPI) {
  pi.on("agent_end", async (_event, ctx) => {
    try {
      const wikiRoot = findWikiRoot(ctx.cwd)
      if (!wikiRoot) return

      const script = path.join(wikiRoot, "tools", "health-check.sh")
      const result = await pi.exec("bash", [script], {
        timeout: HEALTH_CHECK_TIMEOUT_MS,
        signal: ctx.signal,
      })
      if (result.killed) return

      const output = result.stdout.trim()
      if (output) console.warn(output)
    } catch {
      // Fail open so wiki health checks do not disrupt sessions
      return
    }
  })
}
