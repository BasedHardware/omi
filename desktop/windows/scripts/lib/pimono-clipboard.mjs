// Run with the packaged Electron as Node. pi catches native clipboard load
// failures, so a working CLI by itself does not prove this binding shipped.
import { createRequire } from 'node:module'
import { realpathSync } from 'node:fs'
import { join } from 'node:path'
import { assertPathInsidePackagedRoot } from '../verify-packaged-main-runtime.mjs'

// Resolve a junction to the build once, but do not follow package links outside it.
const root = realpathSync(process.argv[2])
const dir = join(root, 'node_modules', '@mariozechner', 'clipboard-win32-x64-msvc')
const require = createRequire(import.meta.url)
const entry = require.resolve(dir)
assertPathInsidePackagedRoot(dir, entry, 'clipboard binding')
if (!entry.endsWith('.node')) throw new Error(`expected a packaged .node file, got ${entry}`)

const binding = require(entry)
if (typeof binding.getText !== 'function' || typeof binding.setText !== 'function') {
  throw new Error('clipboard binding did not export getText and setText')
}
console.log('PACKAGED_CLIPBOARD_OK')
