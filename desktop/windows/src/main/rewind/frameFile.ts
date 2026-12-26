import { readFile, realpath, stat, unlink } from 'fs/promises'
import { extname, resolve, sep } from 'path'
import { isAccountFrame, rewindRoot } from './paths'
import { getRewindAccount } from './rewindAccount'

export const MAX_REWIND_FRAME_BYTES = 8 * 1024 * 1024

export function isRewindFramePath(root: string, imagePath: string): boolean {
  const resolvedRoot = resolve(root)
  const resolvedPath = resolve(imagePath)
  return (
    extname(resolvedPath).toLowerCase() === '.jpg' &&
    (resolvedPath === resolvedRoot || resolvedPath.startsWith(resolvedRoot + sep))
  )
}

export function isRewindFrameSizeAllowed(bytes: number): boolean {
  return bytes <= MAX_REWIND_FRAME_BYTES
}

async function canonicalRewindFramePath(root: string, imagePath: string): Promise<string> {
  if (!isRewindFramePath(root, imagePath)) throw new Error('invalid frame path')
  const [canonicalRoot, canonicalPath] = await Promise.all([realpath(root), realpath(imagePath)])
  if (!isRewindFramePath(canonicalRoot, canonicalPath)) throw new Error('invalid frame path')
  const metadata = await stat(canonicalPath)
  if (!metadata.isFile()) throw new Error('invalid frame path')
  return canonicalPath
}

export async function readRewindFrame(root: string, imagePath: string): Promise<Buffer> {
  const canonicalPath = await canonicalRewindFramePath(root, imagePath)
  const metadata = await stat(canonicalPath)
  if (!isRewindFrameSizeAllowed(metadata.size)) throw new Error('frame exceeds preview size limit')
  return readFile(canonicalPath)
}

/** Read a frame for the signed-in account. The check is on the resolved path, so neither a
 *  link nor a short name leads to another account's file. */
export async function readAccountFrame(imagePath: string): Promise<Buffer> {
  const account = getRewindAccount()
  const [root, path] = await Promise.all([realpath(rewindRoot()), realpath(imagePath)])
  if (!account || !isAccountFrame(root, path, account)) throw new Error('invalid frame path')
  return readRewindFrame(rewindRoot(), imagePath)
}

export async function removeRewindFrame(root: string, imagePath: string): Promise<void> {
  await unlink(await canonicalRewindFramePath(root, imagePath))
}
