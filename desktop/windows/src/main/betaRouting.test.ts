import { createPackageFromFiles } from '@electron/asar'
import { spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

function readEnvFile(name: string): Record<string, string> {
  const contents = readFileSync(resolve(__dirname, '../../', name), 'utf8')
  return Object.fromEntries(
    contents
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith('#') && line.includes('='))
      .map((line) => {
        const separator = line.indexOf('=')
        return [line.slice(0, separator), line.slice(separator + 1)]
      })
  )
}

describe('Windows release routing profiles', () => {
  it('keeps the stable profile on production services', () => {
    const env = readEnvFile('.env.example')
    expect(env.VITE_OMI_API_BASE).toBe('https://api.omi.me')
    expect(env.VITE_OMI_DESKTOP_API_BASE).toBe('https://desktop-backend-hhibjajaja-uc.a.run.app')
  })

  it('keeps the development profile available for local tests', () => {
    const env = readEnvFile('.env.beta.example')
    expect(env.VITE_OMI_API_BASE).toBe('https://api.omiapi.com')
    expect(env.VITE_OMI_DESKTOP_API_BASE).toBe('https://desktop-backend-dt5lrfkkoa-uc.a.run.app')
  })

  it('builds and checks all Windows releases against production', () => {
    const workflow = readFileSync(
      resolve(__dirname, '../../../../.github/workflows/desktop_windows_release.yml'),
      'utf8'
    )
    expect(workflow).toContain('Copy-Item .env.example .env')
    expect(workflow).not.toContain('Copy-Item .env.beta.example .env')
    const guard = 'node scripts/verify-release-origins.mjs dist/win-unpacked/resources/app.asar'
    expect(workflow.indexOf(guard)).toBeGreaterThan(workflow.indexOf('run: pnpm build:win'))
    expect(workflow.indexOf(guard)).toBeLessThan(workflow.indexOf('gh release create'))
  })
})

describe('packaged Windows API origins', () => {
  const api = 'https://api.omi.me'
  const desktop = 'https://desktop-backend-hhibjajaja-uc.a.run.app'
  const main = [api, api + '/*', desktop + '/*'].join('\0')
  const renderer = `const omiApi = makeClient("${api}");\nconst desktopApi = makeClient("${desktop}");`

  it.each([
    ['production', main, renderer, true],
    ['wrong API', main, renderer.replace(api, 'https://api.omiapi.com'), false],
    ['wrong desktop host', main, renderer.replace(desktop, 'https://other.invalid'), false],
    ['missing renderer clients', main, '', false],
    ['duplicate declarations', main, renderer + '\n' + renderer, false],
    ['missing desktop permission', main.replace(desktop, 'https://other.invalid'), renderer, false],
    ['wrong main API', main.replace(api, 'https://api.omiapi.com'), renderer, false],
    ['mixed profile', main, renderer + '\nconst other = "https://api.omiapi.com";', false]
  ] as const)('%s', async (_, bytecode, code, accepted) => {
    const dir = mkdtempSync(resolve(tmpdir(), 'omi-origins-'))
    try {
      const archive = resolve(dir, 'app.asar')
      mkdirSync(resolve(dir, 'app/out/main'), { recursive: true })
      mkdirSync(resolve(dir, 'app/out/renderer/assets'), { recursive: true })
      writeFileSync(resolve(dir, 'app/out/main/index.jsc'), bytecode)
      writeFileSync(resolve(dir, 'app/out/renderer/assets/shared.js'), code)
      const app = resolve(dir, 'app')
      const files = readdirSync(app, { recursive: true }).map((name) => resolve(app, name))
      await createPackageFromFiles(app, archive, files)
      const script = resolve(__dirname, '../../scripts/verify-release-origins.mjs')
      const result = spawnSync(process.execPath, [script, archive], { encoding: 'utf8' })
      expect(result.status, result.stderr).toBe(accepted ? 0 : 1)
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })
})
