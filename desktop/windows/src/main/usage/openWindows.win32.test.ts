// The window list against real Windows (the "Windows build smoke" CI job runs it; it is
// skipped elsewhere). A wrong signature here would make every chat screenshot refuse.
import { spawn, type ChildProcess } from 'node:child_process'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { listOpenWindows, type OpenWindow } from './nativeForeground'

const TITLE = 'Omi window list check'
const windowScript = (state: string): string =>
  `Add-Type -AssemblyName System.Windows.Forms; $f = New-Object Windows.Forms.Form; ` +
  `$f.Text = '${TITLE} ${state}'; $f.WindowState = '${state}'; [Windows.Forms.Application]::Run($f)`

describe.runIf(process.platform === 'win32')('listOpenWindows on real Windows', () => {
  let children: ChildProcess[] = []
  beforeAll(() => {
    children = ['Normal', 'Minimized'].map((state) =>
      spawn('powershell.exe', ['-NoProfile', '-Command', windowScript(state)], { stdio: 'ignore' })
    )
  })
  afterAll(() => children.forEach((child) => child.kill()))

  it('finds each window with its title, program and state', async () => {
    const find = (state: string): OpenWindow | undefined =>
      listOpenWindows()?.find((w) => w.title === `${TITLE} ${state}`)
    await expect.poll(() => find('Normal') && find('Minimized'), { timeout: 30_000 }).toBeTruthy()
    expect(find('Normal')).toMatchObject({
      program: 'powershell',
      minimized: false,
      cloaked: false
    })
    expect(find('Normal')!.rect!.width).toBeGreaterThan(0)
    expect(find('Minimized')).toMatchObject({ program: 'powershell', minimized: true })
    // Nothing on the desktop may stay unreadable: one such window blocks every picture. A window
    // that closes while the list is made can be unreadable once.
    await expect
      .poll(() => listOpenWindows()?.filter((w) => !w.minimized && !w.cloaked && !w.program))
      .toEqual([])
  }, 40_000)
})
