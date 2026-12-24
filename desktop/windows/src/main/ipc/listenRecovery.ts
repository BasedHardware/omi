import { createHash, randomUUID } from 'node:crypto'
import {
  closeSync,
  existsSync,
  fsyncSync,
  mkdirSync,
  openSync,
  readdirSync,
  statSync,
  unlinkSync,
  writeFileSync,
  writeSync
} from 'node:fs'
import { join } from 'node:path'

// Explicit local-copy opt-in. Never infer custody from a successful send. The
// WAV is the recovery artifact, including the ambiguous tail on socket death.
// Never automatically re-upload an earlier recording into a new conversation.
export class ListenRecovery {
  readonly owner: string
  readonly path: string
  private readonly marker: string
  private bytes = 0
  private fd?: number
  private readonly limit: number
  private blocked = false

  constructor(root: string, uid: string, budget = 1024 ** 3) {
    this.owner = createHash('sha256').update(uid).digest('hex')
    const dir = join(root, this.owner)
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    this.marker = join(dir, 'paused')
    this.path = join(dir, new Date().toISOString().replace(/:/g, '-') + '-' + randomUUID() + '.wav')
    this.limit =
      budget -
      44 -
      readdirSync(dir)
        .filter((name) => name.endsWith('.wav'))
        .reduce((sum, name) => sum + statSync(join(dir, name)).size, 0)
  }

  matches(uid: string): boolean {
    return this.owner === createHash('sha256').update(uid).digest('hex')
  }

  get paused(): boolean {
    return this.blocked || existsSync(this.marker)
  }

  pause(): void {
    this.blocked = true
    writeFileSync(this.marker, '1', { mode: 0o600, flush: true })
  }

  async check(token: string): Promise<boolean> {
    try {
      const response = await fetch('https://api.omi.me/v4/listen/storage-capacity', {
        headers: { Authorization: 'Bearer ' + token },
        redirect: 'error',
        signal: AbortSignal.timeout(10000)
      })
      if (response.status !== 200 || (await response.json()).available !== true) return false
      if (existsSync(this.marker)) unlinkSync(this.marker)
      this.blocked = false
      return true
    } catch {
      return false
    }
  }

  append(pcm: Buffer): void {
    if (!pcm.length) return
    if (pcm.length % 2 || this.bytes + pcm.length > this.limit)
      throw new Error('Recovery file full')
    this.fd ??= openSync(this.path, 'wx', 0o600)
    if (writeSync(this.fd, pcm, 0, pcm.length, 44 + this.bytes) !== pcm.length)
      throw new Error('Short PCM write')
    this.bytes += pcm.length
    const header = Buffer.alloc(44)
    header.write('RIFF')
    header.writeUInt32LE(36 + this.bytes, 4)
    header.write('WAVEfmt ', 8)
    header.writeUInt32LE(16, 16)
    header.writeUInt16LE(1, 20)
    header.writeUInt16LE(1, 22)
    header.writeUInt32LE(16000, 24)
    header.writeUInt32LE(32000, 28)
    header.writeUInt16LE(2, 32)
    header.writeUInt16LE(16, 34)
    header.write('data', 36)
    header.writeUInt32LE(this.bytes, 40)
    if (writeSync(this.fd, header, 0, 44, 0) !== 44) throw new Error('Short WAV write')
    fsyncSync(this.fd)
  }

  close(): void {
    if (this.fd !== undefined) closeSync(this.fd)
    this.fd = undefined
  }
}
