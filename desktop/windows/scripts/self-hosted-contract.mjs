// Self-hosted route contract check. Scans the client source for every backend
// route string it can call (~658 today vs ~40 the shim serves), so route drift
// surfaces as a command output instead of a broken page. Two modes:
//
//   node scripts/self-hosted-contract.mjs [srcRoot]   → TSV inventory (stdout)
//   node scripts/self-hosted-contract.mjs --check [baseUrl]
//     Fetch `<baseUrl>/routes` ({served:[{prefix,methods}],notLocal:[{prefix,reason}]})
//     and list client routes under no served nor notLocal prefix.
//     Exit 1 = uncovered routes, 2 = shim unreachable/too old (no /routes).
//
// Base resolution for --check: CLI arg → OMI_SELFHOST_BASE (process env →
// desktop/windows/.env, which is git-ignored). Like VITE_OMI_API_BASE, the
// private-build default lives only in .env so it never leaks into stock builds.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { readDotEnv } from './lib/omi-auth.mjs'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const DEFAULT_ROOT = path.resolve(HERE, '..', 'src')

// ── scanner ─────────────────────────────────────────────────────────────────

function listSourceFiles(root) {
  const files = []
  ;(function walk(d) {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      const p = path.join(d, e.name)
      if (e.isDirectory()) walk(p)
      else if (
        /\.tsx?$/.test(e.name) &&
        !/\.test\.tsx?$|\.e2e\.|\/test\//.test(p) &&
        !/pimono|node_modules/.test(p)
      ) {
        files.push(p)
      }
    }
  })(root)
  return files
}

// String literals starting /v1/…/v4/, /identitytoolkit.googleapis.com/,
// /securetoken.googleapis.com/ — quoted with ', ", or `.
const LIT_RE =
  /(['"`])(\/(?:v[1-4]|identitytoolkit\.googleapis\.com|securetoken\.googleapis\.com)\/[^'"`\n]*?)\1/g

/**
 * Scan `root` for route string literals. Byte-compatible with the
 * orchestration baseline inventory (tools/client-routes.baseline.tsv):
 * `${…}` → `{}`, query strings and trailing slashes stripped, verbs inferred
 * from axios-style `.get(`/`method: 'POST'`/`fetch(` context.
 * @returns {{ routes: {route: string, verbs: string[], files: string[]}[], fileCount: number }}
 */
export function scanRoutes(root) {
  const files = listSourceFiles(root)
  const out = new Map()
  for (const f of files) {
    const s = fs.readFileSync(f, 'utf8')
    for (const m of s.matchAll(LIT_RE)) {
      const route =
        m[2]
          .replace(/\$\{[^}]*\}/g, '{}')
          .replace(/[?&].*$/, '')
          .replace(/\/$/, '') || '/'
      const before = s.slice(Math.max(0, m.index - 60), m.index)
      const after = s.slice(m.index, m.index + 420)
      const verbs = new Set()
      const vm = /\.(\w+)\(\s*[`'"]?$/.exec(before)
      if (vm && /^(get|post|put|patch|delete)$/i.test(vm[1])) verbs.add(vm[1].toUpperCase())
      for (const mm of after.matchAll(/method:\s*['"`](\w+)['"`]/g)) verbs.add(mm[1].toUpperCase())
      if (/^fetch\(/m.test(before.slice(-8)) || /fetch\(\s*[`'"]$/.test(before)) {
        const mm2 = /method:\s*['"`](\w+)['"`]/.exec(after)
        verbs.add(mm2 ? mm2[1].toUpperCase() : 'GET')
      }
      const fm = /(\w+)\(\s*[`'"]$/.exec(before)
      if (fm && !verbs.size) verbs.add('fn:' + fm[1])
      if (!verbs.size) verbs.add('?')
      const e = out.get(route) ?? { verbs: new Set(), files: new Set() }
      for (const v of verbs) e.verbs.add(v)
      e.files.add(path.relative(root, f).replace(/\\/g, '/'))
      out.set(route, e)
    }
  }
  const routes = [...out]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([route, e]) => ({ route, verbs: [...e.verbs], files: [...e.files] }))
  return { routes, fileCount: files.length }
}

export function formatTsv(routes) {
  return routes
    .map((r) => `${r.verbs.join('/')}\t${r.route}\t${r.files.slice(0, 2).join(',')}`)
    .join('\n')
}

// ── contract check ──────────────────────────────────────────────────────────

// Auth is proxied by the shim regardless of its route table, and the Google
// emulator paths are never shim routes — excluded from coverage matching.
function isAuthRoute(route) {
  return (
    route.startsWith('/v1/auth/') ||
    route.startsWith('/identitytoolkit.googleapis.com/') ||
    route.startsWith('/securetoken.googleapis.com/')
  )
}

/** Treat `{}` and `{id}` as the same placeholder, drop trailing slashes. */
export function normaliseForMatch(p) {
  return String(p)
    .replace(/\{[^}]*\}/g, '{}')
    .replace(/\/+$/, '')
}

/**
 * Client routes under no served nor notLocal shim prefix.
 * @param {{route: string}[]} routes scanned client routes
 * @param {{served?: {prefix: string}[], notLocal?: {prefix: string}[]}} manifest shim /routes payload
 */
export function findUncovered(routes, manifest) {
  const prefixes = [...(manifest?.served ?? []), ...(manifest?.notLocal ?? [])]
    .map((e) => normaliseForMatch(e?.prefix ?? ''))
    .filter(Boolean)
  const uncovered = routes.filter((r) => {
    if (isAuthRoute(r.route)) return false
    const n = normaliseForMatch(r.route)
    return !prefixes.some((p) => n === p || n.startsWith(p.endsWith('/') ? p : p + '/'))
  })
  return { uncovered, prefixCount: prefixes.length }
}

// ── CLI ─────────────────────────────────────────────────────────────────────

async function main() {
  const argv = process.argv.slice(2)
  const checkIdx = argv.indexOf('--check')
  const positional = argv.filter((a, i) => i !== checkIdx && (i < checkIdx || i > checkIdx + 1))
  if (checkIdx === -1) {
    const root = path.resolve(positional[0] ?? DEFAULT_ROOT)
    const { routes, fileCount } = scanRoutes(root)
    console.log(formatTsv(routes))
    console.error('routes', routes.length, 'files', fileCount)
    return 0
  }

  const baseArg =
    argv[checkIdx + 1] && !argv[checkIdx + 1].startsWith('--') ? argv[checkIdx + 1] : undefined
  const dotenv = readDotEnv(path.resolve(HERE, '..', '.env'))
  const base = (baseArg ?? process.env.OMI_SELFHOST_BASE ?? dotenv.OMI_SELFHOST_BASE ?? '').replace(
    /\/+$/,
    ''
  )
  if (!base) {
    console.error(
      'no shim base: pass --check <baseUrl> or set OMI_SELFHOST_BASE (env or desktop/windows/.env)'
    )
    return 2
  }

  let res
  try {
    res = await fetch(base + '/routes')
  } catch (err) {
    console.error(
      `cannot reach ${base}/routes: ${err instanceof Error ? err.message : String(err)}`
    )
    return 2
  }
  if (res.status === 404) {
    console.error(
      `shim too old: GET ${base}/routes returned 404 — deploy a shim that serves /routes`
    )
    return 2
  }
  if (!res.ok) {
    console.error(`GET ${base}/routes failed: HTTP ${res.status}`)
    return 2
  }
  const manifest = await res.json().catch(() => null)
  if (manifest === null || typeof manifest !== 'object' || Array.isArray(manifest)) {
    console.error(`unexpected /routes payload from ${base} (expected {served, notLocal})`)
    return 2
  }

  const root = path.resolve(positional[0] ?? DEFAULT_ROOT)
  const { routes } = scanRoutes(root)
  const { uncovered, prefixCount } = findUncovered(routes, manifest)
  for (const r of uncovered) console.log(`${r.route}\t${r.files.slice(0, 2).join(',')}`)
  console.error(
    `${uncovered.length} of ${routes.length} client routes uncovered by ${prefixCount} shim prefixes (${base}/routes)`
  )
  return uncovered.length ? 1 : 0
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = await main()
}
