// Self-hosted UI sweep — drives the REAL packaged app over CDP through every
// route and settings tab, and FAILS (exit 1) on anything a self-hosted build
// must not do: error-boundary copy, pageerrors, console errors, failed
// requests, a broken conversation detail, or renderer traffic to any host
// outside localhost + the shim (posthog.com in particular).
//
// WHAT IT DOES
//   1. Seeds a THROWAWAY profile with the signed-in session + renderer state
//      copied read-only from the real profile — the same machinery as
//      run-packaged-tool-sweep.mjs, which exports nothing, so the minimal
//      parts are copied here (seed list, boot flags, onboarding bypass).
//   2. Boots the packaged exe against that isolated profile with a CDP port.
//   3. Visits every route + every settings tab the build actually shows,
//      opens the FIRST conversation in the list, and screenshots each surface
//      to %TEMP%/omi-ui-sweep/.
//   4. Prints a per-route table; exit code 1 if ANY assertion failed:
//        - every route renders >= 50 chars with no error-boundary copy
//        - 0 pageerrors, 0 console errors, 0 failed requests ("Failed to
//          load resource: NNN" console echoes of HTTP >=400 responses are
//          diagnostic-only — the shim's DESIGNED 501 for cloud-only routes
//          must not fail the sweep)
//        - first conversation detail renders transcript text (not the
//          "no longer exists" local-id dead end)
//        - no renderer request to posthog.com or any host other than
//          localhost / 127.0.0.1 / the shim host
//
// LIVE + NOT HERMETIC: needs a machine already signed in (real profile) and
// the shim reachable. Not wired into `pnpm test` / CI. Run after a build:
//   pnpm build:win
//   pnpm test:selfhost-ui
// Or against another build's exe: OMI_UI_SWEEP_APP=<path to omi-windows.exe>.
//
// Env:
//   OMI_UI_SWEEP_APP       — exe to boot (default: ./dist/win-unpacked/omi-windows.exe).
//                            NEVER the installed app under %LOCALAPPDATA%/Programs
//                            (refused below).
//   OMI_UI_SWEEP_CDP_PORT  — CDP port (default: 9544)
//   OMI_UI_SWEEP_AUTH_FILE — firebase-auth.json to seed (default:
//                            %APPDATA%/omi-windows/firebase-auth.json, read-only copy;
//                            its directory also supplies the renderer state to seed)
//   OMI_SELFHOST_BASE | desktop/windows/.env VITE_OMI_API_BASE — shim base used
//                            for the host allowlist + the transcript cross-check.

import { spawn, execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { cpSync, existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { readDotEnv } from './lib/omi-auth.mjs'

const require = createRequire(import.meta.url)
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

const EXE = path.resolve(
  process.env.OMI_UI_SWEEP_APP || path.join(ROOT, 'dist', 'win-unpacked', 'omi-windows.exe')
)
const CDP_PORT = Number(process.env.OMI_UI_SWEEP_CDP_PORT || 9544)
const AUTH_FILE = path.resolve(
  process.env.OMI_UI_SWEEP_AUTH_FILE ||
    path.join(process.env.APPDATA || '', 'omi-windows', 'firebase-auth.json')
)
// The signed-in profile the session + renderer state are copied OUT of (read-only).
const SRC_PROFILE = path.dirname(AUTH_FILE)
const OUT_DIR = path.join(tmpdir(), 'omi-ui-sweep')

const dotenv = readDotEnv(path.join(ROOT, '.env'))
const SHIM_BASE = (
  process.env.OMI_SELFHOST_BASE ||
  dotenv.OMI_SELFHOST_BASE ||
  dotenv.VITE_OMI_API_BASE ||
  ''
).replace(/\/+$/, '')
const SHIM_HOST = SHIM_BASE ? new URL(SHIM_BASE).hostname : ''
const ALLOWED_HOSTS = new Set(['localhost', '127.0.0.1', SHIM_HOST].filter(Boolean))

// Every route that renders real content. Redirects (/, /live, /chat, /insights)
// and unknown paths are excluded: they have no content of their own to assert.
const ROUTES = [
  '/home',
  '/conversations',
  '/memories',
  '/goals',
  '/tasks',
  '/apps',
  '/rewind',
  '/knowledge-graph',
  '/settings',
  '/conversations/live'
]
const SLOW_ROUTES = new Set(['/rewind', '/knowledge-graph'])

// Renderer state that must ride along with firebase-auth.json so the app boots
// signed-in AND past onboarding (copied from run-packaged-tool-sweep.mjs).
const SEED_RENDERER_STATE = ['Local State', 'Local Storage', 'IndexedDB', 'Session Storage']

const failures = []
function assertOk(cond, msg) {
  if (!cond) failures.push(msg)
}
function fail(msg) {
  console.error(`\n[self-hosted-ui-sweep] FAIL: ${msg}\n`)
  process.exitCode = 1
  process.exit(1)
}

if (!SHIM_BASE) {
  fail('no shim base: set OMI_SELFHOST_BASE or VITE_OMI_API_BASE in desktop/windows/.env')
}
if (!existsSync(EXE)) {
  fail(`exe not found at ${EXE}\n  Build first: pnpm build:win, or set OMI_UI_SWEEP_APP`)
}
const installedRoot =
  (process.env.LOCALAPPDATA || '') && path.join(process.env.LOCALAPPDATA, 'Programs')
if (
  installedRoot &&
  path.resolve(EXE).toLowerCase().startsWith(path.resolve(installedRoot).toLowerCase())
) {
  fail(`refusing to launch the installed app (${EXE}); point OMI_UI_SWEEP_APP at a build copy`)
}
if (!existsSync(AUTH_FILE)) {
  fail(
    `no Firebase session at ${AUTH_FILE}\n  Sign in to Omi in the app first, or set OMI_UI_SWEEP_AUTH_FILE.`
  )
}

const chromium = require('playwright').chromium
const profileDir = mkdtempSync(path.join(tmpdir(), 'omi-ui-sweep-profile-'))
let child = null

async function cleanup() {
  try {
    if (child && child.pid) {
      execFileSync('taskkill', ['/pid', String(child.pid), '/t', '/f'], {
        windowsHide: true,
        stdio: 'ignore'
      })
    }
  } catch {
    /* already gone */
  }
  // The throwaway profile holds a copy of the signed-in session — it must not
  // linger in %TEMP%. Windows can keep handles open briefly after taskkill /f
  // (a first rmSync then fails), so retry after a delay.
  for (const delay of [0, 1000, 2500]) {
    await sleep(delay)
    try {
      rmSync(profileDir, { recursive: true, force: true })
      return
    } catch {
      /* retry */
    }
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function main() {
  rmSync(OUT_DIR, { recursive: true, force: true })
  mkdirSync(OUT_DIR, { recursive: true })

  // --- seed + boot (minimal copy of run-packaged-tool-sweep.mjs) ---
  mkdirSync(profileDir, { recursive: true })
  cpSync(AUTH_FILE, path.join(profileDir, 'firebase-auth.json'))
  for (const name of SEED_RENDERER_STATE) {
    const src = path.join(SRC_PROFILE, name)
    if (existsSync(src)) cpSync(src, path.join(profileDir, name), { recursive: true })
  }
  console.log(`[self-hosted-ui-sweep] seeded session + renderer state from ${SRC_PROFILE}`)
  console.log(`[self-hosted-ui-sweep] booting ${EXE}`)
  console.log(`[self-hosted-ui-sweep] isolated profile: ${profileDir}`)
  child = spawn(EXE, [`--user-data-dir=${profileDir}`, `--remote-debugging-port=${CDP_PORT}`], {
    env: { ...process.env, OMI_AUTOMATION: '0' },
    stdio: ['ignore', 'ignore', 'ignore'],
    windowsHide: true
  })

  const browser = await connectWithRetry(`http://127.0.0.1:${CDP_PORT}`, 30_000)
  const page = await findMainPage(browser, 25_000)
  if (!page) throw new Error('main app window (index.html) never appeared')

  // Capture errors on every renderer page, including windows opened later
  // (bar/glow/capture). HTTP errors are classified by response URL/status:
  // only the shim's designed 501 responses are expected.
  const errors = {
    pageerror: [],
    console: [],
    resource: [],
    requestfailed: [],
    http: [],
    expected501: []
  }
  const attach = (p) => {
    p.on('pageerror', (e) => errors.pageerror.push(String(e.message).slice(0, 200)))
    p.on('console', (m) => {
      if (m.type() !== 'error') return
      const t = m.text()
      if (/^Failed to load resource: the server responded with a status of \d+/.test(t)) {
        errors.resource.push(t.slice(0, 160))
      } else {
        errors.console.push(t.slice(0, 220))
      }
    })
    p.on('requestfailed', (r) =>
      errors.requestfailed.push(
        `${r.method()} ${r.url().slice(0, 110)} ${r.failure()?.errorText ?? ''}`
      )
    )
    p.on('response', (r) => {
      if (r.status() >= 400) {
        const detail = `${r.status()} ${r.request().method()} ${r.url().slice(0, 160)}`
        if (r.status() === 501 && new URL(r.url()).hostname === SHIM_HOST) {
          errors.expected501.push(detail)
        } else {
          errors.http.push(detail)
        }
      }
    })
  }
  for (const ctx of browser.contexts()) {
    ctx.pages().forEach(attach)
    ctx.on('page', attach)
  }

  // Onboarding bypass + reload (same shape as run-packaged-tool-sweep.mjs):
  // seeded prefs can lack onboardingCompletedAt, leaving the app on the wizard.
  // Also stamp backgroundConsentAt (else the one-time "runs in the background"
  // modal overlays every surface and intercepts clicks) and force
  // continuousRecording OFF so the sweep never listens through the mic.
  await page.evaluate(() => {
    const KEY = 'omi-windows-prefs-v1'
    let prefs = {}
    try {
      prefs = JSON.parse(localStorage.getItem(KEY) || '{}')
    } catch {
      prefs = {}
    }
    if (typeof prefs.onboardingCompletedAt !== 'number') prefs.onboardingCompletedAt = Date.now()
    if (typeof prefs.backgroundConsentAt !== 'number') prefs.backgroundConsentAt = Date.now()
    prefs.continuousRecording = false
    localStorage.setItem(KEY, JSON.stringify(prefs))
  })
  await page.reload({ waitUntil: 'domcontentloaded' }).catch(() => {})

  // Authed shell = past login AND past onboarding, with real content painted.
  // Deliberately generic (not a sidebar selector): older builds drove
  // Conversations from the Home hub instead of a rail link.
  await page.waitForFunction(
    () =>
      !/^(#\/(onboarding|login)?|)$/.test(location.hash) &&
      document.body.innerText.trim().length > 100,
    null,
    { timeout: 60_000 }
  )
  console.log('[self-hosted-ui-sweep] signed-in shell is ready.')

  // --- routes ---
  const rows = []
  for (const r of ROUTES) {
    await page.evaluate((h) => {
      location.hash = '#' + h
    }, r)
    await sleep(SLOW_ROUTES.has(r) ? 5000 : 3200)
    const info = await page.evaluate(() => {
      const t = document.body.innerText
      // "…not available on this build" is a DESIGNED self-hosted empty state
      // (Apps.selfHosted.test.tsx), not error copy — excluded on purpose.
      const re =
        /something went wrong|couldn.t load|could not load|failed to load|error boundary|crashed/i
      const m = t.match(re)
      return {
        chars: t.trim().length,
        head: t.replace(/\s+/g, ' ').slice(0, 100),
        broken: m ? m[0] : ''
      }
    })
    await page
      .screenshot({ path: path.join(OUT_DIR, `${r.replace(/\//g, '_') || 'root'}.png`) })
      .catch(() => {})
    rows.push({ route: r, ...info })
    assertOk(info.chars >= 50, `route ${r}: rendered ${info.chars} chars (< 50)`)
    assertOk(!info.broken, `route ${r}: error copy "${info.broken}"`)
  }

  // --- first conversation detail ---
  let detailRow = { id: '(none)', chars: 0, head: '', broken: '', transcript: 'unchecked' }
  await page.evaluate(() => {
    location.hash = '#/conversations'
  })
  try {
    await page.waitForSelector('a[href*="#/conversations/"]', { timeout: 30_000 })
  } catch {
    failures.push('conversations list rendered no rows (no a[href*="#/conversations/"])')
  }
  const firstHref = await page.evaluate(() => {
    const a = [...document.querySelectorAll('a[href*="#/conversations/"]')].find((el) =>
      /^#\/conversations\/(?!live\/?$)[^/]+$/.test(el.getAttribute('href') || '')
    )
    return a ? a.getAttribute('href') : null
  })
  if (!firstHref) {
    failures.push('conversations list rendered no conversation rows')
  } else {
    await page.locator('a[href*="#/conversations/"]').first().click()
    await sleep(4000)
    const id = decodeURIComponent(firstHref.split('/conversations/')[1])
    const info = await page.evaluate(() => {
      const t = document.body.innerText
      const re = /no longer exists|not found|something went wrong|couldn.t load/i
      const m = t.match(re)
      const flat = t.replace(/\s+/g, ' ').trim()
      return { chars: flat.length, head: flat.slice(0, 100), text: flat, broken: m ? m[0] : '' }
    })
    await page.screenshot({ path: path.join(OUT_DIR, 'conversation-detail.png') }).catch(() => {})
    // Cross-check: the transcript the shim holds for THIS id must be on screen.
    const snippet = await page.evaluate(
      async ({ base, cid }) => {
        try {
          const j = await fetch(`${base}/v1/conversations/${encodeURIComponent(cid)}`).then((r) =>
            r.json()
          )
          return String(j.transcript_segments?.[0]?.text || j.transcript || '')
            .replace(/\s+/g, ' ')
            .trim()
            .slice(0, 60)
        } catch {
          return ''
        }
      },
      { base: SHIM_BASE, cid: id }
    )
    const rendered = snippet ? info.text.includes(snippet) : false
    detailRow = {
      id,
      chars: info.chars,
      head: info.head,
      broken: info.broken,
      transcript: snippet ? (rendered ? 'rendered' : 'MISSING') : 'no transcript in shim row'
    }
    assertOk(!info.broken, `conversation detail (${id}): error copy "${info.broken}"`)
    assertOk(info.chars >= 50, `conversation detail (${id}): rendered ${info.chars} chars (< 50)`)
    assertOk(
      snippet !== '',
      `conversation detail (${id}): shim row has no transcript to cross-check`
    )
    assertOk(rendered, `conversation detail (${id}): transcript text not rendered`)
  }

  // --- settings tabs (enumerated from the rail the build actually shows) ---
  await page.evaluate(() => {
    location.hash = '#/settings'
  })
  await sleep(1500)
  const rail = page
    .locator('nav')
    .filter({ has: page.getByRole('button', { name: 'Back', exact: true }) })
    .first()
  let tabLabels = []
  try {
    await rail.waitFor({ state: 'visible', timeout: 20_000 })
    await page.waitForFunction(() => {
      const nav = [...document.querySelectorAll('nav')].find((n) =>
        [...n.querySelectorAll('button')].some((b) => (b.textContent || '').trim() === 'Back')
      )
      return !!nav && [...nav.querySelectorAll('button')].some(
        (b) => (b.textContent || '').trim() !== 'Back' && !b.disabled
      )
    }, { timeout: 20_000 })
    tabLabels = await rail.locator('button').evaluateAll((buttons) =>
      buttons.map((b) => (b.textContent || '').trim()).filter((t) => t && t !== 'Back')
    )
  } catch (error) {
    failures.push(`settings rail did not become ready: ${error.message}`)
  }
  if (!tabLabels.length) failures.push('settings rail rendered no tabs')
  const tabRows = []
  for (const label of tabLabels) {
    const button = rail.locator('button', { hasText: label }).first()
    let clickError = null
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        await button.waitFor({ state: 'visible', timeout: 20_000 })
        await page.waitForFunction((text) => {
          const nav = [...document.querySelectorAll('nav')].find((n) =>
            [...n.querySelectorAll('button')].some((b) => (b.textContent || '').trim() === 'Back')
          )
          return !!nav && [...nav.querySelectorAll('button')].some((b) =>
            (b.textContent || '').includes(text) && !b.disabled
          )
        }, label, { timeout: 20_000 })
        await button.click({ timeout: 15_000 })
        clickError = null
        break
      } catch (error) {
        clickError = error
      }
    }
    if (clickError) {
      const info = { chars: 0, snippet: '', bad: '' }
      tabRows.push({ label, ...info, failure: clickError.message })
      assertOk(false, `settings tab ${label}: click failed after retry (${clickError.message})`)
      console.log(`[self-hosted-ui-sweep] settings tab ${label} click failed; continuing`)
      continue
    }
    await sleep(2200)
    const info = await page.evaluate(() => {
      const re =
        /something went wrong|couldn.t load|could not load|failed to load|error boundary|crashed/i
      // Normal tabs keep every panel mounted but only the active one visible
      // (display:none => offsetParent null); the memories tab renders the full
      // Memories page instead of a section.
      const vis = [...document.querySelectorAll('section')].filter((s) => s.offsetParent !== null)
      const panel = vis.length
        ? vis.map((s) => s.innerText).join('\n')
        : (document.querySelector('.min-h-0.flex-1')?.innerText ?? '')
      const m = panel.match(re)
      return {
        chars: panel.trim().length,
        snippet: panel.replace(/\s+/g, ' ').slice(0, 90),
        bad: m ? m[0] : ''
      }
    })
    await page
      .screenshot({ path: path.join(OUT_DIR, `settings_${label.replace(/[^a-z]/gi, '')}.png`) })
      .catch(() => {})
    tabRows.push({ label, ...info })
    assertOk(info.chars >= 50, `settings tab ${label}: rendered ${info.chars} chars (< 50)`)
    assertOk(!info.bad, `settings tab ${label}: error copy "${info.bad}"`)
  }

  // --- hosts contacted by the renderer ---
  const hosts = await page.evaluate(() =>
    performance
      .getEntriesByType('resource')
      .map((e) => e.name)
      .filter((n) => /^https?:/.test(n))
      .map((n) => new URL(n).hostname)
      .filter((v, i, a) => a.indexOf(v) === i)
  )
  const disallowed = hosts.filter((h) => !ALLOWED_HOSTS.has(h))
  assertOk(disallowed.length === 0, `renderer contacted non-local hosts: ${disallowed.join(', ')}`)

  // --- global error assertions ---
  // net::ERR_ABORTED = a cancelled load (a window closing / reload racing a
  // lazy chunk), not a network failure — every other failure text counts.
  const realReqFailures = errors.requestfailed.filter((e) => !/ERR_ABORTED/.test(e))
  assertOk(errors.pageerror.length === 0, `${errors.pageerror.length} pageerror(s)`)
  assertOk(errors.console.length === 0, `${errors.console.length} console error(s)`)
  assertOk(realReqFailures.length === 0, `${realReqFailures.length} failed request(s)`)
  assertOk(errors.http.length === 0, `${errors.http.length} unexpected HTTP error response(s)`)

  await browser.close().catch(() => {})

  // --- table ---
  console.log('\n=== SELF-HOSTED UI SWEEP ===')
  console.log(`app: ${EXE}\nshim: ${SHIM_BASE} (allowed hosts: ${[...ALLOWED_HOSTS].join(', ')})`)
  console.log(`screenshots: ${OUT_DIR}`)
  console.log('\nROUTE                         chars errcopy  head')
  for (const r of rows) {
    console.log(
      `${r.route.padEnd(28)} ${String(r.chars).padStart(5)} ${r.broken ? 'YES ' : '    '}   ${r.head.slice(0, 88)}${r.broken ? ` ⟪${r.broken}⟫` : ''}`
    )
  }
  if (tabRows.length) {
    console.log('\nSETTINGS TAB                 chars errcopy  result')
    for (const r of tabRows) {
      console.log(`${r.label.padEnd(28)} ${String(r.chars).padStart(5)} ${r.bad ? 'YES ' : '    '}   ${r.failure ? `FAIL: ${r.failure.slice(0, 80)}` : r.snippet}`)
    }
  }
  console.log(
    `\nCONVERSATION DETAIL           chars errcopy  transcript\n${detailRow.id.padEnd(28)} ${String(detailRow.chars).padStart(5)} ${detailRow.broken ? 'YES ' : '    '}   ${detailRow.transcript} — ${detailRow.head.slice(0, 70)}`
  )
  console.log('\nSETTINGS TAB          chars errcopy  snippet')
  for (const t of tabRows) {
    console.log(
      `${t.label.padEnd(20)} ${String(t.chars).padStart(5)} ${t.bad ? 'YES ' : '    '}   ${t.snippet.slice(0, 88)}`
    )
  }
  console.log(`\nhosts contacted: ${hosts.join(', ') || '(none)'}`)
  const errTotal = errors.pageerror.length + errors.console.length + realReqFailures.length
  if (errTotal > 0 || errors.http.length > 0 || errors.expected501.length > 0) {
    const norm = (s) => s.replace(/\d+/g, 'N').slice(0, 160)
    const counts = new Map()
    for (const e of [
      ...errors.pageerror.map((e) => `pageerror: ${e}`),
      ...errors.console.map((e) => `console: ${e}`),
      ...realReqFailures.map((e) => `reqfailed: ${e}`)
    ]) {
      counts.set(norm(e), (counts.get(norm(e)) ?? 0) + 1)
    }
    console.log('\nERRORS (normalized, count):')
    for (const [k, n] of [...counts].sort((a, b) => b[1] - a[1]).slice(0, 25))
      console.log(String(n).padStart(4), k)
    if (errors.http.length) {
      console.log('\nUNEXPECTED HTTP >=400 responses:')
      for (const e of [...new Set(errors.http)]) console.log('  ', e)
    }
    if (errors.resource.length) {
      console.log('\nCHROMIUM HTTP error console echoes (asserted by response URL/status):')
      for (const e of [...new Set(errors.resource)]) console.log('   console:', e)
    }
    if (errors.expected501.length) {
      console.log('\nEXPECTED 501 (shim cloud-only routes):')
      for (const e of [...new Set(errors.expected501)]) console.log('  ', e)
    }
  }

  if (failures.length) {
    console.log(`\nASSERTION FAILURES (${failures.length}):`)
    for (const f of failures) console.log(`  - ${f}`)
    throw new Error(`${failures.length} assertion(s) failed`)
  }
  console.log('\n[self-hosted-ui-sweep] PASS — all assertions held.\n')
}

async function connectWithRetry(url, timeoutMs) {
  const deadline = Date.now() + timeoutMs
  let lastErr
  while (Date.now() < deadline) {
    try {
      return await chromium.connectOverCDP(url)
    } catch (e) {
      lastErr = e
      await sleep(500)
    }
  }
  throw new Error(`could not connect to CDP at ${url}: ${lastErr}`)
}

async function findMainPage(browser, timeoutMs) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    for (const ctx of browser.contexts()) {
      for (const p of ctx.pages()) {
        const u = p.url()
        if (u.includes('index.html') && !u.includes('#/')) return p
      }
    }
    await sleep(500)
  }
  return null
}

for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => {
    cleanup().finally(() => process.exit(130))
  })
}

main()
  .catch((e) => {
    // NOT fail(): fail() calls process.exit, which would SKIP .finally(cleanup)
    // and leak the booted app (a leaked electron.exe once locked another
    // build's dist). Cleanup must run on every exit path.
    console.error(`\n[self-hosted-ui-sweep] FAIL: ${e && e.stack ? e.stack : String(e)}\n`)
    process.exitCode = 1
  })
  .finally(cleanup)
