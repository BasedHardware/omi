import { describe, it, expect } from 'vitest'
import { globToPackageName, windowsPackagedGlobs } from './gen-pimono-unpack.mjs'

describe('verify-pimono-unpack cross-platform filters', () => {
  it('globToPackageName strips node_modules prefix and trailing glob', () => {
    expect(globToPackageName('node_modules/@mariozechner/clipboard-linux-x64-gnu/**')).toBe(
      '@mariozechner/clipboard-linux-x64-gnu'
    )
  })

  it('drift removed filter keeps optional platform siblings not installed on host', () => {
    const fresh = ['node_modules/@mariozechner/clipboard-linux-x64-gnu/**']
    const committed = [
      'node_modules/@mariozechner/clipboard-linux-x64-gnu/**',
      'node_modules/@mariozechner/clipboard-win32-x64-msvc/**'
    ]
    const optionalPlatformSiblingGlobs = ['node_modules/@mariozechner/clipboard-win32-x64-msvc/**']
    const freshSet = new Set(fresh)
    const optionalPlatformSiblingSet = new Set(optionalPlatformSiblingGlobs)

    const added = fresh.filter((g) => !new Set(committed).has(g))
    const removed = committed.filter((g) => !freshSet.has(g) && !optionalPlatformSiblingSet.has(g))

    expect(added).toEqual([])
    expect(removed).toEqual([])
  })

  it('completeness skips optional platform siblings missing on disk', () => {
    const committed = [
      'node_modules/@mariozechner/clipboard-linux-x64-gnu/**',
      'node_modules/@mariozechner/clipboard-win32-x64-msvc/**'
    ]
    const optionalPlatformSiblingGlobs = ['node_modules/@mariozechner/clipboard-win32-x64-msvc/**']
    const optionalPlatformSiblingSet = new Set(optionalPlatformSiblingGlobs)
    const installed = new Set(['node_modules/@mariozechner/clipboard-linux-x64-gnu/**'])

    const missingOnDisk = []
    for (const glob of committed) {
      if (installed.has(glob)) continue
      if (optionalPlatformSiblingSet.has(glob)) continue
      missingOnDisk.push(globToPackageName(glob))
    }

    expect(missingOnDisk).toEqual([])
  })
})

describe('Windows x64 packaged pi-mono closure', () => {
  const x64 = 'node_modules/@mariozechner/clipboard-win32-x64-msvc/**'
  const arm = 'node_modules/@mariozechner/clipboard-win32-arm64-msvc/**'
  const linux = 'node_modules/@mariozechner/clipboard-linux-x64-gnu/**'
  const darwin = 'node_modules/@mariozechner/clipboard-darwin-universal/**'
  const runtime = 'node_modules/jiti/**'

  it('checks the installed binding and runtime without requiring optional siblings', () => {
    const globs = Object.freeze([runtime, x64, arm, linux, darwin])
    const optionalPlatformSiblingGlobs = [arm, linux, darwin]
    expect(windowsPackagedGlobs({ globs, optionalPlatformSiblingGlobs })).toEqual([runtime, x64])
  })

  it('still requires the x64 binding even if it was missing at install time', () => {
    const globs = [x64, arm]
    expect(windowsPackagedGlobs({ globs, optionalPlatformSiblingGlobs: globs })).toEqual([x64])
  })

  it('does not exempt unrelated optional dependencies or non-optional packages', () => {
    const globs = [runtime, linux]
    expect(windowsPackagedGlobs({ globs, optionalPlatformSiblingGlobs: [runtime] })).toEqual(globs)
  })
})
