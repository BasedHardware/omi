import { useEffect, useState } from 'react'
import { toast } from '../../../../lib/toast'
import { useMemories } from '../../../../hooks/useMemories'
import { getXSession } from '../../../../lib/xSession'
import { ConnectorRow, PillButton } from './ConnectorRow'
import { ConnectorBrandMark } from './ConnectorBrandMark'
import type { XAccount, XStatus, XSyncResult } from '../../../../../../shared/types'

// X (Twitter) import row: type a name, see which account it is, confirm, import its
// public posts. The backend finishes an import on its own if this panel closes.

const NOT_CONNECTED: XStatus = { connected: false, postCount: 0, memoryCount: 0, syncing: false }

const count = (n: number, one: string, many: string): string => `${n} ${n === 1 ? one : many}`

function reasonFor(error?: string): string {
  if (error === 'no_public_posts')
    return "That account has no public posts Omi can read. Private accounts can't be imported."
  if (error === 'rapidapi_not_configured') return "Importing from X isn't available right now."
  return "Omi couldn't read that account's posts. Try again later."
}

// Unreadable status shows the same start as "nothing imported yet".
async function readStatus(): Promise<XStatus> {
  const session = await getXSession()
  return session ? window.omi.xStatus(session).catch(() => NOT_CONNECTED) : NOT_CONNECTED
}

export function XConnector(): React.JSX.Element {
  const { refresh } = useMemories()
  const [status, setStatus] = useState(NOT_CONNECTED)
  const [name, setName] = useState('')
  const [account, setAccount] = useState<XAccount | null>(null)
  const [busy, setBusy] = useState<'finding' | 'importing' | null>(null)
  const [problem, setProblem] = useState('')

  useEffect(() => {
    let live = true
    void readStatus().then((s) => live && setStatus(s))
    return () => {
      live = false
    }
  }, [])

  const find = async (): Promise<void> => {
    const typed = name.trim().replace(/^@/, '')
    if (!typed || busy) return
    setBusy('finding')
    setProblem('')
    try {
      const session = await getXSession()
      if (!session) return setProblem('Sign in to Omi first.')
      const found = await window.omi.xFindAccount(session, typed)
      setAccount(found)
      if (!found) setProblem(`There is no X account named @${typed}.`)
    } catch {
      setProblem(`Couldn't look up @${typed}. Check the spelling and try again.`)
    } finally {
      setBusy(null)
    }
  }

  const importPosts = async (handle?: string): Promise<void> => {
    setBusy('importing')
    setProblem('')
    const from = `@${handle ?? status.handle}`
    try {
      const session = await getXSession()
      if (!session) return setProblem('Sign in to Omi first.')
      const r: XSyncResult = await window.omi.xSync(session, handle)
      if (!r.success) {
        setProblem(reasonFor(r.error))
        toast(`Nothing imported from ${from}`, { tone: 'error', body: reasonFor(r.error) })
        return
      }
      if (r.newPosts > 0)
        toast(`Imported ${count(r.newPosts, 'public post', 'public posts')} from ${from}`, {
          tone: 'success'
        })
      else toast(`No new public posts from ${from}`)
      setAccount(null)
      setStatus(await readStatus())
      if (r.memoriesCreated > 0) await refresh()
    } catch {
      setProblem(reasonFor())
      toast(`Couldn't import from ${from}`, { tone: 'error', body: reasonFor() })
    } finally {
      setBusy(null)
    }
  }

  const disconnect = async (): Promise<void> => {
    const session = await getXSession()
    if (!session) return
    try {
      await window.omi.xDisconnect(session)
      setStatus(NOT_CONNECTED)
      toast('X disconnected. Imported posts stay in Omi.', { tone: 'success' })
    } catch (e) {
      toast('Could not disconnect', { tone: 'error', body: (e as Error).message })
    }
  }

  const importing = busy === 'importing' || status.syncing

  return (
    <ConnectorRow
      iconNode={<ConnectorBrandMark brand="x" />}
      title="X (Twitter)"
      description={
        status.connected
          ? `Public posts from @${status.handle} · ${count(status.postCount, 'post', 'posts')}, ${count(status.memoryCount, 'memory', 'memories')}`
          : 'Import your public posts by name. No X sign-in.'
      }
      action={
        status.connected && (
          <>
            <PillButton tone="neutral" onClick={() => importPosts()} disabled={importing}>
              {importing ? 'Importing…' : 'Sync now'}
            </PillButton>
            <PillButton tone="ghost" onClick={disconnect}>
              Disconnect
            </PillButton>
          </>
        )
      }
    >
      {(!status.connected || problem) && (
        <div className="space-y-2">
          {status.connected ? null : account ? (
            <div className="flex items-center gap-2">
              <div className="min-w-0 flex-1 text-[13px]">
                <div className="truncate font-semibold text-home-ink">
                  {account.name} · @{account.handle}
                </div>
                <div className="line-clamp-2 text-home-muted">{account.bio}</div>
              </div>
              <PillButton tone="ghost" onClick={() => setAccount(null)} disabled={importing}>
                Not me
              </PillButton>
              <PillButton onClick={() => importPosts(account.handle)} disabled={importing}>
                {importing ? 'Importing…' : 'Import public posts'}
              </PillButton>
            </div>
          ) : (
            <form
              className="flex items-center gap-2"
              onSubmit={(e) => {
                e.preventDefault()
                void find()
              }}
            >
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Your X name, like @name"
                aria-label="Your X name"
                className="input-field text-[13px]"
              />
              <PillButton type="submit" disabled={!name.trim() || busy !== null}>
                {busy === 'finding' ? 'Finding…' : 'Find account'}
              </PillButton>
            </form>
          )}
          {problem && (
            <p role="alert" className="text-[12.5px] text-home-muted">
              {problem}
            </p>
          )}
        </div>
      )}
    </ConnectorRow>
  )
}
