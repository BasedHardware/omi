// Erasing Rewind history when a person signs out.
//
// What has to go is written down first (rewind-erase.json) and crossed off only when it is
// done, so an erase that a locked file, a full disk or a quit interrupts is finished later:
// at the next launch, and before the account can use Rewind again.
//
// The files are moved out of reach first and deleted in the background: a long history is
// tens of thousands of files. Nothing here deletes images outside <userData>/rewind.
import { app } from 'electron'
import { existsSync, readFileSync, renameSync, rmSync, writeFileSync } from 'fs'
import { mkdir, readdir, readFile, rename, rm, writeFile } from 'fs/promises'
import { basename, join } from 'path'
import { allRewindImagePaths, deleteRewindRows } from '../ipc/db'
import { removeRewindFrame } from './frameFile'
import { HELD_DB, heldImagePaths, isRealDir, reason } from './heldFile'
import { ACCOUNT_DIR_RE, accountDirName, isSharedFrame, realSubdirs, rewindRoot } from './paths'

interface Erase {
  /** The rows in the main database still have to go. */
  rows: boolean
  /** Names of account dirs. */
  dirs: string[]
  /** Images outside those dirs. */
  files: string[]
}

const TRASH_RE = /^\.trash-/
const TRASH_LIST = 'files.json'
/** Windows refuses to move or delete a file another process still has open. */
const RETRY = { maxRetries: 5, retryDelay: 100 }
const RETRY_LATER_MS = 60_000

const recordPath = (): string => join(app.getPath('userData'), 'rewind-erase.json')

function readRecord(): Erase | null {
  if (!existsSync(recordPath())) return null
  const text = readFileSync(recordPath(), 'utf-8')
  const strings = (v: unknown): string[] =>
    Array.isArray(v) ? v.filter((s): s is string => typeof s === 'string') : []
  try {
    const { rows, dirs, files } = JSON.parse(text)
    return {
      rows: rows !== false,
      dirs: strings(dirs).filter((n) => ACCOUNT_DIR_RE.test(n)),
      files: strings(files)
    }
  } catch {
    return { rows: true, dirs: [], files: [] }
  }
}

function saveRecord(erase: Erase): void {
  if (!erase.rows && erase.dirs.length === 0 && erase.files.length === 0) {
    rmSync(recordPath(), { force: true, ...RETRY })
    return
  }
  writeFileSync(`${recordPath()}.tmp`, JSON.stringify(erase), 'utf-8')
  renameSync(`${recordPath()}.tmp`, recordPath())
}

let running: Promise<unknown> = Promise.resolve()
function oneAtATime<T>(fn: () => Promise<T>): Promise<T> {
  const run = running.then(fn)
  running = run.catch(() => undefined)
  return run
}

/** Log a failure that the record or the next pass takes care of. */
function tolerate(fn: () => void): void {
  try {
    fn()
  } catch (e) {
    console.warn('[rewind] erase step failed:', reason(e))
  }
}

/** Erase the history of `uid`. `wipe` clears the rows; when it fails, this fails. */
export function eraseHistory(uid: string | null, wipe: () => Promise<void>): Promise<void> {
  return oneAtATime(async () => {
    const erase: Erase = { rows: true, dirs: uid ? [accountDirName(uid)] : [], files: [] }
    tolerate(() => {
      const earlier = readRecord()
      erase.dirs.push(...(earlier?.dirs ?? []))
      erase.files.push(...(earlier?.files ?? []))
    })
    tolerate(() => {
      const paths = allRewindImagePaths()
      erase.files.push(...(uid ? paths.filter((p) => isSharedFrame(rewindRoot(), p)) : paths))
    })
    tolerate(() => saveRecord(erase))
    await settle(erase, wipe)
  })
}

/** Finish an earlier erase. Throws while `uid` cannot be given its history yet. Returns
 *  true when the rows in the main database were still part of it. */
export function finishErase(
  uid: string | null,
  wipe: () => Promise<void> | void = deleteRewindRows
): Promise<boolean> {
  return oneAtATime(async () => {
    const erase = readRecord()
    if (!erase) return false
    const { rows } = erase
    const left = await settle(erase, wipe)
    if (uid && left.dirs.includes(accountDirName(uid))) throw new Error('erase not finished')
    return rows
  })
}

/** Returns what is still left to erase. */
async function settle(erase: Erase, wipe: () => Promise<void> | void): Promise<Erase> {
  const left: Erase = { rows: false, dirs: [...new Set(erase.dirs)], files: erase.files }
  try {
    for (const name of left.dirs) {
      const paths = heldImagePaths(join(rewindRoot(), name))
      left.files.push(...paths.filter((p) => isSharedFrame(rewindRoot(), p)))
    }
    left.files = [...new Set(left.files)]
    tolerate(() => saveRecord({ ...left, rows: erase.rows }))
    left.dirs = await moveToTrash(left.dirs, left.files)
    left.files = []
  } catch (e) {
    console.warn('[rewind] could not erase every file yet:', reason(e))
  }
  if (erase.rows) await wipe()
  saveRecord(left)
  if (left.dirs.length + left.files.length > 0) retryLater()
  void emptyRewindTrash()
  return left
}

function retryLater(): void {
  const again = (): void =>
    void finishErase(null).catch((e) => console.warn('[rewind] erase step failed:', reason(e)))
  setTimeout(again, RETRY_LATER_MS).unref()
}

let filling: string | null = null

/** Returns the dirs that still hold rows, because held.db could not be moved. */
async function moveToTrash(dirs: string[], files: string[]): Promise<string[]> {
  const root = rewindRoot()
  const present = dirs.filter((name) => existsSync(join(root, name)))
  if (present.length === 0 && files.length === 0) return []
  const trash = join(root, `.trash-${Date.now()}`)
  filling = basename(trash)
  try {
    await mkdir(trash, { recursive: true })
    const stuck: string[] = []
    for (const name of present) {
      stuck.push(...(await moveAside(join(root, name), join(trash, name))))
    }
    await writeTrashList(trash, [...files, ...stuck])
    return present.filter((name) => existsSync(join(root, name, HELD_DB)))
  } finally {
    filling = null
  }
}

/** Move a dir, or file by file when something in it is open. Returns what did not move. */
async function moveAside(from: string, to: string): Promise<string[]> {
  try {
    await rename(from, to)
    return []
  } catch (e) {
    if (!isRealDir(from)) throw e
    await mkdir(to, { recursive: true })
  }
  const stuck: string[] = []
  for (const entry of await readdir(from, { withFileTypes: true })) {
    const path = join(from, entry.name)
    if (entry.isDirectory()) stuck.push(...(await moveAside(path, join(to, entry.name))))
    else await renameFile(path, join(to, entry.name)).catch(() => stuck.push(path))
  }
  return stuck
}

async function renameFile(from: string, to: string): Promise<void> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await rename(from, to)
    } catch (e) {
      if (attempt > RETRY.maxRetries) throw e
      await new Promise((r) => setTimeout(r, attempt * RETRY.retryDelay))
    }
  }
}

async function writeTrashList(trash: string, files: string[]): Promise<void> {
  const list = join(trash, TRASH_LIST)
  await writeFile(`${list}.tmp`, JSON.stringify(files), 'utf-8')
  await renameFile(`${list}.tmp`, list)
}

let emptying: Promise<void> = Promise.resolve()

/** Delete what was moved out of reach. One pass at a time. */
export function emptyRewindTrash(): Promise<void> {
  emptying = emptying.then(emptyTrashOnce)
  return emptying
}

async function emptyTrashOnce(): Promise<void> {
  const names = await realSubdirs(rewindRoot())
  for (const name of names.filter((n) => TRASH_RE.test(n) && n !== filling)) {
    const trash = join(rewindRoot(), name)
    try {
      for (const entry of await readdir(trash)) {
        if (entry === TRASH_LIST) continue
        await rm(join(trash, entry), { recursive: true, force: true, ...RETRY })
      }
      const failed = await removeListed(trash)
      if (failed.length > 0) await writeTrashList(trash, failed)
      else await rm(trash, { recursive: true, force: true, ...RETRY })
    } catch (e) {
      console.warn('[rewind] could not finish erasing history yet:', reason(e))
    }
  }
}

/** Returns the files that are still there and can be tried again. */
async function removeListed(trash: string): Promise<string[]> {
  const files = await readTrashList(trash)
  const failed: string[] = []
  for (let i = 0; i < files.length; i += 50) {
    await Promise.all(
      files.slice(i, i + 50).map((f) =>
        removeRewindFrame(rewindRoot(), f).catch((e: NodeJS.ErrnoException) => {
          // No code: a path outside the folder, never to be deleted.
          if (e.code && e.code !== 'ENOENT') failed.push(f)
        })
      )
    )
  }
  return failed
}

/** Empty when there is no list, or a damaged one. */
async function readTrashList(trash: string): Promise<string[]> {
  try {
    const list = JSON.parse(await readFile(join(trash, TRASH_LIST), 'utf-8'))
    return Array.isArray(list) ? list.filter((f) => typeof f === 'string') : []
  } catch (e) {
    if (e instanceof SyntaxError || (e as NodeJS.ErrnoException).code === 'ENOENT') return []
    throw e
  }
}
