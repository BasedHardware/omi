/* eslint-disable @typescript-eslint/explicit-function-return-type -- plain JS Playwright harness */
// Run after pnpm build with node --test e2e/conversation-merge.spec.mjs.
import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'
import { _electron as electron } from 'playwright'

const root = path.resolve(import.meta.dirname, '..')
const shots = path.join(root, 'merge-evidence')
const json = (route, value) =>
  route.fulfill({
    status: 200,
    contentType: 'application/json',
    headers: { 'access-control-allow-origin': '*' },
    json: value
  })
const title = (n) => 'Meeting ' + n
const makeRow = (n) => ({
  id: 'c' + n,
  created_at: new Date(Date.UTC(2026, 5, 30, 12, -n)).toISOString(),
  status: 'completed',
  starred: true,
  structured: { title: title(n), overview: 'Merge test fixture' }
})

// Overlay windows can still be at about:blank when Playwright sees them.
// Match the actual BrowserWindow exposed by the main process under OMI_E2E.
async function mainPage(app) {
  const deadline = Date.now() + 15000
  while (Date.now() < deadline) {
    const id = await app.evaluate(() => globalThis.__omiE2E?.mainWindowId)
    if (id) {
      for (const page of app.windows()) {
        const win = await app.browserWindow(page)
        const matches = await win.evaluate((w, expected) => w?.id === expected, id)
        await win.dispose()
        if (matches) {
          console.log('Selected main window', id, page.url())
          return page
        }
      }
    }
    await delay(100)
  }
  throw new Error(
    'No main window among ' +
      app
        .windows()
        .map((page) => page.url())
        .join(', ')
  )
}

for (const scenario of ['remote-delete', 'older-rollback', 'late-response']) {
  test(scenario, { timeout: 90000 }, async (t) => {
    console.log('Starting', scenario, process.platform)
    const profile = mkdtempSync(path.join(tmpdir(), 'omi-merge-'))
    mkdirSync(shots, { recursive: true })
    const app = await electron.launch({
      args: [
        path.join(root, 'out/main/index.js'),
        '--user-data-dir=' + profile,
        '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost'
      ],
      env: {
        ...process.env,
        OMI_E2E: '1',
        OMI_E2E_FAKE_AUTH: '1',
        OMI_AUTOMATION: '0',
        OMI_SKIP_TUNNEL: '1'
      }
    })
    let page
    let passed = false
    t.after(async () => {
      if (!passed && page && !page.isClosed()) {
        console.log('Failed at', page.url(), { admitted, terminal, olderReads })
        await page
          .screenshot({ path: path.join(shots, scenario + '-failure.png'), timeout: 3000 })
          .catch(() => {})
      }
      await app.close()
      rmSync(profile, { recursive: true, force: true, maxRetries: 3 })
    })

    const older = scenario === 'older-rollback'
    const race = scenario === 'late-response'
    const n = older ? 130 : 1
    const originals = Array.from({ length: older ? 150 : 3 }, (_, i) => makeRow(i + 1))
    const target = { ...makeRow(n + 1), id: 'target', structured: { title: 'Combined meeting' } }
    const ids = ['c' + n, 'c' + (n + 1)]
    let rows = originals
    let admitted = false
    let terminal = false
    let delayedRoute
    let olderReads = 0
    const stale = Promise.withResolvers()
    const allowTerminal = Promise.withResolvers()
    // The packaged renderer serves index.html and its bundles over localhost.
    // Allow that server while keeping even loopback /v1 requests under fixture control.
    await app.context().route(/^https?:/, async (route) => {
      const request = route.request()
      const { protocol, hostname, pathname, searchParams } = new URL(request.url())
      if (
        protocol === 'http:' &&
        hostname === 'localhost' &&
        request.method() === 'GET' &&
        !pathname.startsWith('/v1/')
      ) {
        return route.continue()
      }
      if (pathname === '/v1/folders') return json(route, [])
      if (pathname === '/v1/conversations/merge' && request.method() === 'POST') {
        assert.deepEqual(request.postDataJSON().conversation_ids.sort(), [...ids].sort())
        admitted = true
        return json(route, {
          job_id: 'job-1',
          status: 'merging',
          merged_conversation_id: 'target',
          conversation_ids: ids
        })
      }
      if (pathname === '/v1/conversations/merge/job-1') {
        await allowTerminal.promise
        terminal = true
        const failed = scenario === 'remote-delete'
        rows = failed
          ? originals.slice(1)
          : originals.flatMap((r) => (r.id === ids[1] ? [target] : r.id === ids[0] ? [] : [r]))
        return json(route, {
          job_id: 'job-1',
          state: failed ? 'dead_letter' : 'completed',
          terminal: true,
          outcome: failed ? 'failed' : 'success',
          source_conversation_ids: ids,
          merged_conversation_id: 'target'
        })
      }
      if (pathname === '/v1/conversations') {
        const offset = Number(searchParams.get('offset'))
        const limit = Number(searchParams.get('limit') || 100)
        const answer = rows.slice(offset, offset + limit)
        if (offset) olderReads++
        if (race && admitted && !terminal && searchParams.has('starred') && !delayedRoute) {
          delayedRoute = route
          stale.resolve()
          return
        }
        return json(route, answer)
      }
      return route.abort()
    })
    page = await mainPage(app)
    // Electron's live API header hooks turn Playwright fixture responses into
    // status 0 in XHR. Let the fixtures own the headers in this throwaway session.
    await app.evaluate(({ session }) => {
      session.defaultSession.webRequest.onHeadersReceived(null)
      session.defaultSession.webRequest.onBeforeSendHeaders(null)
    })
    page.on('pageerror', (error) => console.error('Renderer error', error.message))
    page.setDefaultTimeout(15000)
    await page.locator('#root > *').first().waitFor({ state: 'attached' })
    console.log('Renderer mounted', page.url())
    await page.setViewportSize({ width: 1280, height: 800 })
    await page.evaluate(() => {
      localStorage.setItem('omi.lastSignedInUid', 'e2e-user')
      location.hash = '#/conversations'
    })
    const text = (value) => page.getByText(value, { exact: true })
    const button = (name) => page.getByRole('button', { name, exact: true })
    const shot = async (phase, row) => {
      await row.scrollIntoViewIfNeeded()
      await page.screenshot({ path: path.join(shots, scenario + '-' + phase + '.png') })
    }
    await text(title(1)).waitFor()
    if (older) {
      await text(title(100)).evaluate((el) => el.scrollIntoView({ block: 'center' }))
      await text(title(n)).waitFor()
    }
    await shot('before', text(title(n)))
    await page.getByTitle('Select conversations').click()
    await text(title(n)).click()
    await text(title(n + 1)).click()
    await button('Merge').click()
    await text('Merge 2 conversations?').waitFor()
    const admission = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === '/v1/conversations/merge' &&
        response.request().method() === 'POST'
    )
    await page.getByRole('dialog').getByRole('button', { name: 'Merge', exact: true }).click()
    await admission
    await text(title(n)).waitFor({ state: 'detached' })
    if (race) {
      await button('Starred').click()
      await stale.promise
    }
    allowTerminal.resolve()
    if (scenario === 'remote-delete') {
      await text(title(2)).waitFor()
      assert.equal(await text(title(1)).count(), 0)
      await shot('after', text(title(2)))
    } else {
      await text('Combined meeting').waitFor()
      if (older) {
        await shot('completed', text('Combined meeting'))
        const before = olderReads
        rows = originals
        // The type selector has a second All button. Refresh the folder strip.
        await button('Starred')
          .locator('..')
          .getByRole('button', { name: 'All', exact: true })
          .click()
        await text(title(n)).waitFor()
        await text(title(n + 1)).waitFor()
        assert.ok(olderReads > before)
        assert.equal(await text('Combined meeting').count(), 0)
        await shot('after', text(title(n)))
      } else {
        const finished = page.waitForEvent(
          'requestfinished',
          (req) => req === delayedRoute.request()
        )
        await json(delayedRoute, originals)
        await finished
        await page.evaluate(
          () =>
            new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
        )
        assert.equal(await text(title(1)).count(), 0)
        assert.equal(await text(title(2)).count(), 0)
        await shot('after', text('Combined meeting'))
      }
    }
    assert.ok(admitted && terminal)
    passed = true
    console.log(scenario, process.platform, { olderReads, terminal })
  })
}
