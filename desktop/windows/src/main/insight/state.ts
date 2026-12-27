// src/main/insight/state.ts
import { app } from 'electron'
import { join } from 'path'
import { existsSync, readFileSync, writeFileSync } from 'fs'
import type { InsightSettings } from '../../shared/types'

const DEFAULTS: InsightSettings = {
  notificationStyle: 'omi'
}

function statePath(): string {
  return join(app.getPath('userData'), 'insights.json')
}

let cache: InsightSettings | null = null
let savedDenylist: string[] = []

/** Earlier versions stored the selection alongside the notification style. */
export function getInsightDenylist(): string[] {
  getInsightSettings()
  return savedDenylist
}

export function getInsightSettings(): InsightSettings {
  if (cache) return cache
  try {
    if (existsSync(statePath())) {
      const raw = JSON.parse(readFileSync(statePath(), 'utf8')) as Partial<InsightSettings> & {
        denylist?: unknown
      }
      if (Array.isArray(raw.denylist))
        savedDenylist = raw.denylist.filter((v): v is string => typeof v === 'string')
      cache = {
        notificationStyle: raw.notificationStyle === 'native' ? 'native' : 'omi'
      }
      return cache
    }
  } catch {
    /* corrupt → defaults */
  }
  cache = { ...DEFAULTS }
  return cache
}

export function updateInsightSettings(patch: Partial<InsightSettings>): InsightSettings {
  const next = { ...getInsightSettings(), ...patch }
  cache = next
  try {
    writeFileSync(
      statePath(),
      JSON.stringify(savedDenylist.length ? { ...next, denylist: savedDenylist } : next, null, 2)
    )
  } catch {
    /* best-effort */
  }
  return next
}
