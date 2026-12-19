import { afterEach, describe, expect, it } from 'vitest'
import { spawnSync } from 'node:child_process'
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { delimiter, join } from 'node:path'

const probe = join(import.meta.dirname, 'lib', 'pimono-clipboard.mjs')
const binding = '@mariozechner/clipboard-win32-x64-msvc'
const roots = []

function fixture() {
  const root = mkdtempSync(join(tmpdir(), 'pi packaged smoke-'))
  roots.push(root)
  return root
}

function runProbe(main, contents, linkedRoot = false) {
  const root = fixture()
  const dir = join(root, 'node_modules', binding)
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, 'package.json'), JSON.stringify({ name: binding, main }))
  if (contents !== undefined) writeFileSync(join(dir, main), contents)
  const unpacked = linkedRoot ? join(fixture(), 'win-unpacked') : root
  if (linkedRoot) symlinkSync(root, unpacked, process.platform === 'win32' ? 'junction' : 'dir')
  return spawnSync(process.execPath, [probe, unpacked], { encoding: 'utf8', timeout: 10000 })
}

afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

describe('packaged pi clipboard probe', () => {
  it('rejects an unpacked manifest without its native payload', () => {
    const result = runProbe('missing.node')
    expect(result.status).toBe(1)
    expect(result.stderr).toContain('missing.node')
  })

  it('loads the actual addon rather than accepting an empty file', () => {
    const result = runProbe('invalid.node', '')
    expect(result.status).toBe(1)
    expect(result.stderr).toContain('ERR_DLOPEN_FAILED')
  })

  it('reaches the packaged file through a linked build directory', () => {
    const result = runProbe('invalid.node', '', true)
    expect(result.status).toBe(1)
    expect(result.stderr).toContain('ERR_DLOPEN_FAILED')
  })

  it('does not resolve the addon from outside its package', () => {
    const result = runProbe('../sibling.node', '')
    expect(result.status).toBe(1)
    expect(result.stderr).toContain('resolved outside packaged app root')
  })

  it('does not let a JS fallback stand in for the target binding', () => {
    const result = runProbe('index.cjs', 'module.exports = { getText() {}, setText() {} }')
    expect(result.status).toBe(1)
    expect(result.stderr).toContain('expected a packaged .node file')
  })
})
it('stops on a failed pnpm build even when an old unpacked directory exists', () => {
  const root = fixture()
  const scripts = join(root, 'scripts')
  mkdirSync(scripts)
  for (const file of [
    'verify-pimono-packaged-spawn.mjs',
    'gen-pimono-unpack.mjs',
    'verify-packaged-main-runtime.mjs'
  ]) {
    copyFileSync(join(import.meta.dirname, file), join(scripts, file))
  }
  mkdirSync(join(root, 'dist', 'win-unpacked'), { recursive: true })
  const win = process.platform === 'win32'
  writeFileSync(
    join(root, win ? 'pnpm.cmd' : 'pnpm'),
    win
      ? '@echo off\r\necho called: %*\r\nexit /b 17\r\n'
      : '#!/bin/sh\necho "called: $*"\nexit 17\n',
    { mode: 0o755 }
  )
  const result = spawnSync(process.execPath, [join(scripts, 'verify-pimono-packaged-spawn.mjs')], {
    cwd: root,
    env: { ...process.env, OMI_REUSE_BUILD: '0', PATH: root + delimiter + process.env.PATH },
    encoding: 'utf8',
    timeout: 10000
  })
  expect(result.stdout).toContain('called: run build:win:unpack')
  expect(result.stderr).toContain('build:win:unpack exited 17')
  expect(result.status).toBe(1)
})
