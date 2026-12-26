// Check the packaged clients, since Vite environment overrides can change a
// release even when the selected .env file looks correct.
import { normalize } from 'node:path'
import { extractFile, listPackage } from '@electron/asar'

const archive = process.argv[2]
const api = 'https://api.omi.me'
const desktop = 'https://desktop-backend-hhibjajaja-uc.a.run.app'
const clients = { omiApi: api, desktopApi: desktop }
const main = extractFile(archive, normalize('out/main/index.jsc')).toString('latin1')
// Electron's V8 bytecode retains literal strings separated by binary metadata.
const literals = new Set(main.split(/[^\x20-\x7e]+/))
const renderer = listPackage(archive)
  .map((name) => name.replaceAll('\\', '/').replace(/^\//, ''))
  .filter((name) => name.startsWith('out/renderer/') && name.endsWith('.js'))
  .map((name) => extractFile(archive, normalize(name)).toString('utf8'))
  .join('\n')

if (!literals.has(api)) throw new Error('Missing production API origin in packaged main')
for (const [client, origin] of Object.entries(clients)) {
  const declarations = renderer.match(new RegExp(`^const ${client} = .+$`, 'gm')) ?? []
  if (
    declarations.length !== 1 ||
    declarations[0] !== `const ${client} = makeClient("${origin}");`
  ) {
    throw new Error(`Expected one packaged ${client} using ${origin}`)
  }
  if (!literals.has(`${origin}/*`)) {
    throw new Error(`Packaged main is missing the allowed URL pattern for ${client}`)
  }
}
for (const devHost of ['api.omiapi.com', 'desktop-backend-dt5lrfkkoa-uc.a.run.app']) {
  if (main.includes(devHost) || renderer.includes(devHost)) {
    throw new Error(`Found development host in Windows release: ${devHost}`)
  }
}
