import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { afterEach, describe, expect, it } from 'vitest'
import { findUncovered, formatTsv, normaliseForMatch, scanRoutes } from './self-hosted-contract.mjs'

const roots = []

function makeRoot() {
  const root = mkdtempSync(join(tmpdir(), 'omi-selfhost-contract-'))
  roots.push(root)
  return root
}

function writeTs(root, rel, source) {
  const file = join(root, rel)
  mkdirSync(join(root, rel.split('/').slice(0, -1).join('/')), { recursive: true })
  writeFileSync(file, source)
  return file
}

afterEach(() => {
  while (roots.length) rmSync(roots.pop(), { recursive: true, force: true })
})

describe('scanRoutes', () => {
  it('extracts routes with template literals, axios verb hints, and method hints', () => {
    const root = makeRoot()
    writeTs(
      root,
      'lib/api.ts',
      `export const getWidget = (id) => api.get(\`/v1/widgets/\${id}?include=parts\`)
`
    )
    writeTs(
      root,
      'lib/upload.ts',
      `export const upload = (body) => client.post('/v2/widgets', body)
`
    )
    writeTs(
      root,
      'lib/scrape.ts',
      `export const scrape = () =>
  request('/v3/widgets/scrape', { method: 'DELETE', body: null })
`
    )
    writeTs(
      root,
      'lib/ignored.test.ts',
      `export const x = () => api.get('/v1/should-not-appear')\n`
    )

    const { routes, fileCount } = scanRoutes(root)
    expect(fileCount).toBe(3)
    expect(routes).toEqual([
      { route: '/v1/widgets/{}', verbs: ['GET'], files: ['lib/api.ts'] },
      { route: '/v2/widgets', verbs: ['POST'], files: ['lib/upload.ts'] },
      { route: '/v3/widgets/scrape', verbs: ['DELETE'], files: ['lib/scrape.ts'] }
    ])
    expect(formatTsv(routes)).toBe(
      [
        'GET\t/v1/widgets/{}\tlib/api.ts',
        'POST\t/v2/widgets\tlib/upload.ts',
        'DELETE\t/v3/widgets/scrape\tlib/scrape.ts'
      ].join('\n')
    )
  })
})

describe('findUncovered', () => {
  const routes = [
    '/v1/widgets/{}',
    '/v1/widgets/{}/parts',
    '/v1/gadgets',
    '/v2/auth-code',
    '/v1/auth/device',
    '/identitytoolkit.googleapis.com/v1/accounts:signUp'
  ].map((route) => ({ route, verbs: ['?'], files: ['lib/x.ts'] }))

  it('covers served and notLocal prefixes, treating {} and {id} alike', () => {
    const { uncovered, prefixCount } = findUncovered(routes, {
      served: [{ prefix: '/v1/widgets/{id}' }, { prefix: '/v1/gadgets' }],
      notLocal: [{ prefix: '/v2/auth-code', reason: 'Omi cloud only' }]
    })
    expect(prefixCount).toBe(3)
    expect(uncovered.map((r) => r.route)).toEqual([])
  })

  it('reports routes under no prefix, honouring segment boundaries', () => {
    const { uncovered } = findUncovered(routes, { served: [{ prefix: '/v1/widget' }] })
    // '/v1/widget' must not cover '/v1/widgets/{}'; auth + identitytoolkit are skipped.
    expect(uncovered.map((r) => r.route)).toEqual([
      '/v1/widgets/{}',
      '/v1/widgets/{}/parts',
      '/v1/gadgets',
      '/v2/auth-code'
    ])
  })

  it('normalises {id} and trailing slashes to one form', () => {
    expect(normaliseForMatch('/v1/a/{id}/b/{txn_id}')).toBe('/v1/a/{}/b/{}')
    expect(normaliseForMatch('/v1/a/')).toBe('/v1/a')
  })
})
