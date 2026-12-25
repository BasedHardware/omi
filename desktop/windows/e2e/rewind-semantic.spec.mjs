/* eslint-disable @typescript-eslint/explicit-function-return-type -- plain-JS test harness */
// Rewind semantic-search E2E: drives the REAL built app (out/main/index.js) via
// Playwright's _electron and proves two things end to end, with nothing mocked
// inside the app:
//   1. Screen text never goes to the embedding API: not on launch, not on search.
//   2. Vectors an earlier build stored still answer a search, and retention still
//      deletes them with their frames.
//
// The Gemini proxy is intercepted WITHOUT touching production code: the session
// relayed over `rewind:setEmbedSession` carries its own `desktopApiBase`, so we
// point the app at a local stub server and it makes real net.fetch calls to it.
// No real Gemini/Firebase credentials are involved, and no live API is hit.
//
// Frames and vectors are seeded by pre-creating the SQLite file OMI_DB_PATH points
// at (the app's schema bootstrap creates the FTS index + triggers and backfills
// them from these rows).
//
// Build first, then run: `pnpm test:e2e:rewind-semantic`.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { _electron as electron } from 'playwright'
import { createServer } from 'node:http'
import { DatabaseSync } from 'node:sqlite'
import { fileURLToPath } from 'node:url'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const mainEntry = path.join(root, 'out', 'main', 'index.js')

const EMBED_DIM = 3072
const MODEL = 'gemini-embedding-001'

// Frame A: no keyword overlap with the query — it can ONLY be found semantically.
const DOC_A = 'gradient descent optimizer learning rate schedule'
// Frame B: contains the query's words — this is the keyword (FTS) hit.
const DOC_B = 'Q3 quarterly revenue projections for the board deck'
// Frame C: unrelated to both, and semantically orthogonal — must not appear.
const DOC_C = 'chocolate chip cookie recipe with brown butter'
// Frame E: OLD (older than the retention window we set). Its vector is derived
// from the user's screen, so retention must delete it along with the frame.
const DOC_E = 'expired private banking password reset page'
// Frame F: read by OCR but without a stored vector. Its text must stay on the PC.
const DOC_F = 'offer letter draft waiting for a signature'
const QUERY = 'quarterly revenue projections'

/** A 3072-dim one-hot unit vector — already normalized, like the real API's output. */
function basisVector(index) {
  const values = new Array(EMBED_DIM).fill(0)
  values[index] = 1
  return values
}

// The stub's semantic "space": the query's vector equals the one stored for FRAME A
// (cosine 1.0) and is orthogonal to B, C and E (cosine 0). So a correct merge returns
// B first (keyword) and then adds A (semantic recall FTS could never find).
const vectorForText = (text) => basisVector(text === QUERY ? 0 : 7)

/** Stub of the desktop-backend Gemini proxy. Records every call it receives. */
async function startProxyStub() {
  const calls = []
  let failEmbedContent = false

  const server = createServer((req, res) => {
    let body = ''
    req.on('data', (c) => (body += c))
    req.on('end', () => {
      const payload = JSON.parse(body || '{}')
      calls.push({
        url: req.url,
        auth: req.headers.authorization,
        payload
      })

      // The non-fatal path: a dead embedding backend must degrade search to
      // keyword-only rather than erroring out.
      if (failEmbedContent && req.url.endsWith(':embedContent')) {
        res.writeHead(500).end('{}')
        return
      }

      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end(
        JSON.stringify({ embedding: { values: vectorForText(payload.content.parts[0].text) } })
      )
    })
  })

  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  return {
    base: `http://127.0.0.1:${server.address().port}`,
    calls,
    setFailEmbedContent: (v) => (failEmbedContent = v),
    close: () => new Promise((r) => server.close(r))
  }
}

/** Pre-create omi.db with OCR'd frames and the vectors an earlier build stored for
 *  frames 1-5. Frame 6 has text but no vector: the old launch backfill would have
 *  sent it to the embedding API, this build must not. */
function seedDb(dbPath) {
  const db = new DatabaseSync(dbPath)
  db.exec(`
    CREATE TABLE rewind_frames (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      ts INTEGER NOT NULL,
      app TEXT NOT NULL DEFAULT '',
      window_title TEXT NOT NULL DEFAULT '',
      process_name TEXT NOT NULL DEFAULT '',
      ocr_text TEXT NOT NULL DEFAULT '',
      image_path TEXT NOT NULL,
      width INTEGER NOT NULL DEFAULT 0,
      height INTEGER NOT NULL DEFAULT 0,
      indexed INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE rewind_embeddings (frame_id INTEGER PRIMARY KEY, hash TEXT);
    CREATE TABLE rewind_embedding_vectors (
      hash TEXT PRIMARY KEY,
      dim INTEGER,
      model TEXT,
      vec BLOB,
      created_at INTEGER
    );
  `)
  const now = Date.now()
  const insert = db.prepare(
    `INSERT INTO rewind_frames (id, ts, app, window_title, ocr_text, image_path, indexed)
     VALUES (?, ?, ?, ?, ?, ?, 1)`
  )
  // Distinct apps + timestamps so each lands in its own search group.
  insert.run(1, now - 30 * 60_000, 'Notes', 'ml notes', DOC_A, 'C:\\f\\1.jpg')
  insert.run(2, now - 20 * 60_000, 'Slides', 'board deck', DOC_B, 'C:\\f\\2.jpg')
  insert.run(3, now - 10 * 60_000, 'Browser', 'recipes', DOC_C, 'C:\\f\\3.jpg')
  // Frame 4 is a re-screenshot of frame 2's window: byte-identical OCR text, so the
  // two share one stored vector.
  insert.run(4, now - 5 * 60_000, 'Slides', 'board deck', DOC_B, 'C:\\f\\4.jpg')
  // Frame 5 is THREE DAYS old — past the 1-day retention we set below.
  insert.run(5, now - 3 * 24 * 60 * 60_000, 'Bank', 'reset', DOC_E, 'C:\\f\\5.jpg')
  insert.run(6, now - 60_000, 'Mail', 'inbox', DOC_F, 'C:\\f\\6.jpg')

  const map = db.prepare('INSERT INTO rewind_embeddings (frame_id, hash) VALUES (?, ?)')
  for (const [frameId, hash] of [
    [1, 'a'],
    [2, 'b'],
    [3, 'c'],
    [4, 'b'],
    [5, 'e']
  ]) {
    map.run(frameId, hash)
  }
  const store = db.prepare(
    `INSERT INTO rewind_embedding_vectors (hash, dim, model, vec, created_at)
     VALUES (?, ?, ?, ?, ?)`
  )
  ;['a', 'b', 'c', 'e'].forEach((hash, i) => {
    const vec = new Uint8Array(new Float32Array(basisVector(i)).buffer)
    store.run(hash, EMBED_DIM, MODEL, vec, now)
  })
  db.close()
}

/** What is left in the vector store after the app has exited. */
function storedEmbeddings(dbPath) {
  const db = new DatabaseSync(dbPath)
  const rows = db.prepare('SELECT frame_id, hash FROM rewind_embeddings ORDER BY frame_id').all()
  const hashes = db
    .prepare('SELECT hash FROM rewind_embedding_vectors ORDER BY hash')
    .all()
    .map((r) => r.hash)
  db.close()
  return { frameIds: rows.map((r) => r.frame_id), hashes }
}

const until = async (label, fn, timeoutMs = 30_000) => {
  const deadline = Date.now() + timeoutMs
  for (;;) {
    const value = await fn()
    if (value) return value
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${label}`)
    await new Promise((r) => setTimeout(r, 250))
  }
}

test('never sends screen text, and merges already-stored vectors into FTS search', async (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'omi-e2e-rewind-'))
  const dbPath = path.join(dir, 'omi.db')
  seedDb(dbPath)
  // Never picture the machine running the test: only the seeded frames exist.
  writeFileSync(path.join(dir, 'rewind-settings.json'), JSON.stringify({ captureEnabled: false }))

  const stub = await startProxyStub()
  const app = await electron.launch({
    args: [mainEntry, `--user-data-dir=${dir}`],
    env: {
      ...process.env,
      OMI_E2E: '1',
      OMI_AUTOMATION: '0',
      OMI_SKIP_TUNNEL: '1',
      OMI_DB_PATH: dbPath
    }
  })

  t.after(async () => {
    try {
      await app.close()
    } catch {
      /* already closed */
    }
    await stub.close()
    rmSync(dir, { recursive: true, force: true })
  })

  const win = await app.firstWindow()

  // Relay a session pointing at the stub. Re-pushed before each search because the
  // renderer's own auth listener fires a sign-out clear (there is no signed-in
  // Firebase user in E2E) which would otherwise disarm the service.
  const armSession = () =>
    win.evaluate(
      (base) => window.omi.rewindSetEmbedSession({ desktopApiBase: base, token: 'e2e-token' }),
      stub.base
    )

  // The old build swept frames without a vector right after a session arrived.
  await armSession()
  await new Promise((r) => setTimeout(r, 6_000))
  assert.deepEqual(stub.calls, [], 'a session alone sends nothing')

  // --- Hybrid search, in two phases. ---
  // Frames 2 and 4 both contain the query's words, so they are the KEYWORD hits.
  // Frame 1 shares no words with the query at all.
  const ftsIds = [2, 4]

  // Collect phase-2 (semantic) pushes as they arrive.
  await win.evaluate(() => {
    window.__semantic = []
    window.omi.onRewindSearchResults((r) => window.__semantic.push(r))
  })

  // PHASE 1 — keyword results come back WITHOUT waiting on the embedding call.
  // This is the invariant that matters on a flaky network: the query embed can
  // burn ~91s of retries, and the FTS rows must not be held hostage behind it.
  const phase1 = await win.evaluate((q) => window.omi.rewindSearch(q), QUERY)
  assert.deepEqual(
    phase1.map((g) => g.representative.id).sort(),
    ftsIds,
    'phase 1 is keyword-only, and immediate'
  )

  // PHASE 2 — the semantic hit arrives out-of-band and is merged in.
  const groups = await until('the semantic hit to be pushed', async () => {
    await armSession()
    await win.evaluate((q) => window.omi.rewindSearch(q), QUERY)
    return win.evaluate((q) => {
      const last = [...window.__semantic].reverse().find((r) => r.query === q)
      return last && last.groups.some((x) => x.representative.id === 1) ? last.groups : null
    }, QUERY)
  })

  const queryCall = stub.calls[0]
  assert.equal(queryCall.url, `/v1/proxy/gemini/models/${MODEL}:embedContent`)
  assert.equal(queryCall.auth, 'Bearer e2e-token', 'sends the relayed Firebase token')

  const frameIds = groups.map((g) => g.representative.id)
  // Every keyword hit leads; the semantic-only frame is appended AFTER them and
  // never displaces one — that is the whole merge contract, and it must survive
  // GROUPING, which used to re-sort it all by timestamp.
  assert.deepEqual(frameIds.slice(0, 2).sort(), ftsIds, 'FTS results lead')
  assert.equal(frameIds[frameIds.length - 1], 1, 'vector recall is appended, not promoted')
  // Frame 1 is here PURELY because its vector matched — the point of the feature.
  assert.ok(!frameIds.includes(3), 'the orthogonal frame stays out (below the 0.5 floor)')

  // --- Vector failure is non-fatal: keyword results must still render. ---
  stub.setFailEmbedContent(true)
  await armSession()
  await win.evaluate(() => (window.__semantic = []))
  const degraded = await win.evaluate((q) => window.omi.rewindSearch(q), QUERY)
  assert.deepEqual(
    degraded.map((g) => g.representative.id).sort(),
    ftsIds,
    'degrades to keyword-only instead of erroring'
  )
  // ...and no phase-2 push ever contradicts that (a dead embed leg stays silent).
  assert.deepEqual(
    await win.evaluate(() => window.__semantic),
    [],
    'a failed query embed pushes nothing'
  )

  // --- PRIVACY: retention must delete the vectors, not just the frames. ---
  // Drives the REAL retention path (rewind:setSettings -> rewind:pruneNow ->
  // deleteRewindFramesOlderThan) through the app, so this covers db.ts itself and
  // not a replica of its SQL. A vector is derived from the user's screen: if it
  // outlives its frame, "delete my history" silently did not.
  const pruned = await win.evaluate(async () => {
    const s = await window.omi.rewindGetSettings()
    await window.omi.rewindSetSettings({ ...s, retentionDays: 1 })
    return window.omi.rewindPruneNow()
  })
  assert.equal(pruned, 1, 'the 3-day-old frame was pruned')

  await app.close()

  // --- Only the search words ever left the app. ---
  for (const call of stub.calls) {
    assert.equal(call.payload.taskType, 'RETRIEVAL_QUERY')
    assert.equal(call.payload.content.parts[0].text, QUERY)
  }

  // --- Nothing was added to the store, and the pruned frame took its vector along. ---
  assert.deepEqual(storedEmbeddings(dbPath), { frameIds: [1, 2, 3, 4], hashes: ['a', 'b', 'c'] })
})
