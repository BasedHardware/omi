import { createCipheriv, createDecipheriv, createHash, randomBytes, randomUUID } from 'node:crypto'
import {
  closeSync,
  existsSync,
  fsyncSync,
  lstatSync,
  mkdirSync,
  openSync,
  readdirSync,
  readFileSync,
  readSync,
  renameSync,
  unlinkSync,
  writeFileSync,
  writeSync
} from 'node:fs'
import { join } from 'node:path'
import { safeStorage } from 'electron'

const lifetime = 86_400_000
const partSize = 300 * 32000
const active = new Set<string>()
const clipPattern = /^(\d{13})-[\da-f-]{36}\.omir$/i
const legacyPattern = /^\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d\.\d{3}Z-[\da-f-]{36}\.wav$/i

// Keep the account binding inside the OS envelope too. Never replace a key on
// unwrap failure, or use Electron's plaintext Linux fallback.
function accountKey(dir: string, owner: string): Buffer {
  if (
    !safeStorage.isEncryptionAvailable() ||
    (process.platform === 'linux' && safeStorage.getSelectedStorageBackend() === 'basic_text')
  )
    throw new Error('Secure storage unavailable')
  const path = join(dir, 'key')
  if (!existsSync(path)) {
    if (readdirSync(dir).some((name) => clipPattern.test(name))) throw new Error('Missing key')
    const value = owner + ':' + randomBytes(32).toString('hex')
    writeFileSync(path, safeStorage.encryptString(value), { flag: 'wx', mode: 0o600, flush: true })
  }
  const value = safeStorage.decryptString(readFileSync(path))
  if (!value.startsWith(owner + ':')) throw new Error('Wrong account')
  return Buffer.from(value.slice(owner.length + 1), 'hex')
}

// Each frame is independently authenticated. A crash can tear only the tail.
// The byte offset prevents swapping or repeating frames within a recording.
function seal(key: Buffer, id: string, offset: number, pcm: Buffer): Buffer {
  const nonce = randomBytes(12)
  const cipher = createCipheriv('aes-256-gcm', key, nonce)
  cipher.setAAD(Buffer.from(id + ':' + offset))
  const length = Buffer.alloc(4)
  length.writeUInt32LE(pcm.length)
  return Buffer.concat([length, nonce, cipher.update(pcm), cipher.final(), cipher.getAuthTag()])
}

function openClip(key: Buffer, id: string, data: Buffer): Buffer {
  const frames: Buffer[] = []
  for (let p = 0; p + 4 <= data.length; ) {
    const size = data.readUInt32LE(p)
    if (!size || size % 2 || size > partSize) throw new Error('Invalid frame')
    const end = p + 32 + size
    if (end > data.length) break
    const cipher = createDecipheriv('aes-256-gcm', key, data.subarray(p + 4, p + 16))
    cipher.setAAD(Buffer.from(id + ':' + p))
    cipher.setAuthTag(data.subarray(end - 16, end))
    frames.push(cipher.update(data.subarray(p + 16, end - 16)), cipher.final())
    p = end
  }
  if (!frames.length) throw new Error('Incomplete recording')
  const pcm = Buffer.concat(frames)
  const header = Buffer.from(
    '524946460000000057415645666d74201000000001000100803e0000007d0000020010006461746100000000',
    'hex'
  )
  header.writeUInt32LE(pcm.length + 36, 4)
  header.writeUInt32LE(pcm.length, 40)
  return Buffer.concat([header, pcm])
}

// Upgrade only WAVs named by the earlier draft. Keep the original until every
// encrypted part is durable. Deterministic names make an interrupted retry safe.
function migrate(dir: string, owner: string, name: string, stamp: number): void {
  const key = accountKey(dir, owner)
  const path = join(dir, name)
  const fd = openSync(path, 'r')
  try {
    const header = Buffer.alloc(44)
    if (
      readSync(fd, header) !== 44 ||
      header.toString('ascii', 0, 4) !== 'RIFF' ||
      header.toString('ascii', 8, 12) !== 'WAVE'
    )
      throw new Error('Invalid WAV')
    const size = lstatSync(path).size - 44
    if (size <= 0 || size % 2) throw new Error('Incomplete WAV')
    for (let p = 0; p < size; p += partSize) {
      const pcm = Buffer.alloc(Math.min(partSize, size - p))
      if (readSync(fd, pcm) !== pcm.length) throw new Error('Incomplete WAV')
      const id = stamp + Math.floor(p / 32) + '-' + name.slice(-40, -4) + '.omir'
      const target = join(dir, id)
      writeFileSync(target + '.tmp', seal(key, id, 0, pcm), { mode: 0o600, flush: true })
      renameSync(target + '.tmp', target)
    }
  } finally {
    closeSync(fd)
  }
  unlinkSync(path)
}

function clean(dir: string, owner: string): void {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name)
    const clip = name.match(clipPattern)
    const legacy = legacyPattern.test(name)
    if ((!clip && !legacy) || active.has(path)) continue
    const stat = lstatSync(path)
    if (!stat.isFile()) throw new Error('Invalid recording')
    const stamp = clip ? Number(clip[1]) : Math.floor(stat.mtimeMs)
    if (stamp + lifetime <= Date.now()) unlinkSync(path)
    else if (legacy) migrate(dir, owner, name, stamp)
  }
}

export function sweepRecovery(root: string): void {
  if (!existsSync(root)) return
  for (const owner of readdirSync(root)) {
    const dir = join(root, owner)
    if (/^[a-f0-9]{64}$/.test(owner) && lstatSync(dir).isDirectory()) clean(dir, owner)
  }
}

export class ListenRecovery {
  readonly owner: string
  private readonly dir: string
  private readonly marker: string
  private readonly consent: string
  private key?: Buffer
  private fd?: number
  private id = ''
  private bytes = 0
  private blocked = false
  private closed = false

  constructor(
    root: string,
    uid: string,
    private readonly budget = 1024 ** 3
  ) {
    if (!uid) throw new Error('Sign in required')
    this.owner = createHash('sha256').update(uid).digest('hex')
    this.dir = join(root, this.owner)
    mkdirSync(this.dir, { recursive: true, mode: 0o700 })
    if (!lstatSync(this.dir).isDirectory()) throw new Error('Invalid recovery folder')
    this.marker = join(this.dir, 'paused')
    this.consent = join(this.dir, 'consent')
    clean(this.dir, this.owner)
  }

  matches(uid: string): boolean {
    return this.owner === createHash('sha256').update(uid).digest('hex')
  }

  get enabled(): boolean {
    return existsSync(this.consent)
  }

  setEnabled(enabled: boolean): void {
    if (enabled) {
      this.key = accountKey(this.dir, this.owner)
      writeFileSync(this.consent, '1', { flush: true, mode: 0o600 })
    } else if (this.enabled) unlinkSync(this.consent)
  }

  get paused(): boolean {
    return this.blocked || existsSync(this.marker)
  }

  // Reserve the directory entry before capture, so pausing needn't allocate
  // a new file even if the disk filled during recording.
  prepare(): void {
    if (!this.enabled || this.closed) throw new Error('Local recording disabled')
    this.key ??= accountKey(this.dir, this.owner)
    if (!this.paused && !existsSync(join(this.dir, 'ready')))
      writeFileSync(join(this.dir, 'ready'), '1', { mode: 0o600, flush: true })
  }

  pause(): void {
    this.blocked = true
    if (!existsSync(this.marker)) renameSync(join(this.dir, 'ready'), this.marker)
  }

  async check(token: string, current = (): boolean => true): Promise<boolean> {
    try {
      const response = await fetch('https://api.omi.me/v4/listen/storage-capacity', {
        headers: { Authorization: 'Bearer ' + token },
        redirect: 'error',
        signal: AbortSignal.timeout(10000)
      })
      if (
        response.status !== 200 ||
        (await response.json()).available !== true ||
        this.closed ||
        !current()
      )
        return false
      if (existsSync(this.marker)) renameSync(this.marker, join(this.dir, 'ready'))
      this.blocked = false
      return true
    } catch {
      return false
    }
  }

  private finishPart(): void {
    if (this.fd !== undefined) closeSync(this.fd)
    this.fd = undefined
    active.delete(join(this.dir, this.id))
    this.bytes = 0
  }

  append(pcm: Buffer): void {
    if (!pcm.length) return
    if (!this.key || this.closed || !this.enabled || pcm.length % 2 || pcm.length > partSize)
      throw new Error('Cannot record')
    if (this.bytes + pcm.length + 32 > partSize) this.finishPart()
    if (this.fd === undefined) {
      clean(this.dir, this.owner)
      const used = readdirSync(this.dir)
        .filter((name) => clipPattern.test(name))
        .reduce(
          (sum, name) =>
            sum +
            (active.has(join(this.dir, name))
              ? partSize + 32
              : lstatSync(join(this.dir, name)).size),
          0
        )
      this.remaining = this.budget - used
      if (pcm.length + 32 > this.remaining) throw new Error('Recovery file full')
      this.id = Date.now() + '-' + randomUUID() + '.omir'
      const path = join(this.dir, this.id)
      this.fd = openSync(path, 'wx', 0o600)
      active.add(path)
    }
    const frame = seal(this.key, this.id, this.bytes, pcm)
    if (frame.length > this.remaining) throw new Error('Recovery file full')
    if (writeSync(this.fd, frame) !== frame.length) throw new Error('Short recording write')
    fsyncSync(this.fd)
    this.bytes += frame.length
    this.remaining -= frame.length
  }
  private remaining = 0

  clips(): string[] {
    clean(this.dir, this.owner)
    return readdirSync(this.dir)
      .filter((name) => clipPattern.test(name) && !active.has(join(this.dir, name)))
      .sort()
  }

  recover(id: string): Buffer {
    if (!this.clips().includes(id)) throw new Error('Recording unavailable')
    return openClip(accountKey(this.dir, this.owner), id, readFileSync(join(this.dir, id)))
  }

  delete(id: string): void {
    if (!this.clips().includes(id)) throw new Error('Recording unavailable')
    unlinkSync(join(this.dir, id))
  }

  close(): void {
    this.closed = true
    this.key = undefined
    this.finishPart()
  }
}
