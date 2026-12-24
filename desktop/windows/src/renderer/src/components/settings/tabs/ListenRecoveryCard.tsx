import { useCallback, useEffect, useRef, useState } from 'react'
import { ShieldCheck } from 'lucide-react'
import type { RecoveryAction, RecoveryState } from '../../../../../shared/types'
import { SettingRow } from '../SettingRow'
import { Toggle } from '../Toggle'

export function ListenRecoveryCard(): React.JSX.Element | null {
  const [state, setState] = useState<RecoveryState | null>(null)
  const [prompt, setPrompt] = useState<string>()
  const [error, setError] = useState(false)
  const [busy, setBusy] = useState(false)
  const [playing, setPlaying] = useState<string>()
  const player = useRef<HTMLAudioElement | null>(null)
  const request = useRef(0)
  const current = useRef<() => string | undefined>(() => undefined)

  const stop = useCallback((): void => {
    if (player.current) {
      player.current.pause()
      URL.revokeObjectURL(player.current.src)
      player.current = null
    }
    setPlaying(undefined)
  }, [])

  const run = useCallback(
    async (action: RecoveryAction): Promise<void> => {
      const uid = current.current()
      if (!uid) return
      const generation = ++request.current
      const stale = (): boolean => generation !== request.current || current.current() !== uid
      stop()
      setError(false)
      setPrompt(undefined)
      setBusy(true)
      try {
        const result = await window.omi.listenRecovery(uid, action)
        if (stale() || !result) return
        const { audio, ...snapshot } = result
        setState(snapshot)
        if (audio && action.type === 'play') {
          const sound = new Audio(
            URL.createObjectURL(new Blob([new Uint8Array(audio)], { type: 'audio/wav' }))
          )
          player.current = sound
          sound.onended = () => {
            if (player.current === sound) stop()
          }
          setPlaying(action.id)
          await sound.play()
        }
      } catch {
        if (!stale()) {
          stop()
          setError(true)
        }
      } finally {
        if (!stale()) setBusy(false)
      }
    },
    [stop]
  )

  useEffect(() => {
    if (!window.omi?.listenRecovery) return
    let disposed = false
    let unsubscribe: (() => void) | undefined
    void import('../../../lib/firebase').then(({ auth }) => {
      if (disposed) return
      unsubscribe = auth.onAuthStateChanged(() => {
        const uid = auth.currentUser?.uid
        current.current = () => (auth.currentUser?.uid === uid ? uid : undefined)
        request.current++
        stop()
        setState(null)
        setPrompt(undefined)
        setError(false)
        void run({ type: 'list' })
      })
    })
    return () => {
      disposed = true
      current.current = () => undefined
      unsubscribe?.()
      stop()
    }
  }, [run, stop])

  if (!state && !error) return null
  const button =
    'rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white hover:bg-white/15 disabled:opacity-50'
  return (
    <SettingRow
      icon={ShieldCheck}
      title="Local audio recovery"
      subtitle="Keep encrypted copies of conversations on this device for 24 hours, up to 1 GB. Playback stays here and never resends audio. Only turn this on with everyone’s permission."
      keywords="backup recording storage delete listen"
      control={
        state && (
          <Toggle
            on={state.enabled}
            disabled={busy || state.recording}
            onChange={(enabled) => void run({ type: 'consent', enabled })}
            label="Keep encrypted audio on this device"
          />
        )
      }
    >
      <div className="ml-6 space-y-3 text-sm text-text-tertiary">
        {error && (
          <p role="alert" className="text-amber-300">
            Couldn’t access local audio. Check your sign-in and device storage, then refresh.
          </p>
        )}
        {state?.paused && (
          <p className="text-amber-300">Cloud storage is full. Uploads are paused.</p>
        )}
        {state?.recording && <p>Stop recording and refresh to manage the latest copy.</p>}
        <div className="flex items-center justify-between gap-3">
          <span>
            {state?.clips.length
              ? 'Saved on this device · Up to 5 minutes per file'
              : 'No saved audio'}
          </span>
          <button className={button} disabled={busy} onClick={() => void run({ type: 'list' })}>
            Refresh
          </button>
        </div>
        {state?.clips.map((id) => (
          <div key={id} className="flex flex-wrap items-center gap-2 rounded-xl bg-white/5 p-3">
            {prompt === id ? (
              <>
                <span className="mr-auto">Delete this local copy permanently?</span>
                <button className={button} onClick={() => setPrompt(undefined)}>
                  Cancel
                </button>
                <button
                  className="px-2 text-red-300"
                  disabled={busy}
                  onClick={() => void run({ type: 'delete', id })}
                >
                  Delete permanently
                </button>
              </>
            ) : (
              <>
                <span className="mr-auto text-white">
                  {new Date(Number(id.slice(0, 13))).toLocaleString()}
                </span>
                <button
                  className={button}
                  disabled={busy}
                  onClick={() => (playing === id ? stop() : void run({ type: 'play', id }))}
                >
                  {playing === id ? 'Stop' : 'Play'}
                </button>
                <button className="px-2 text-red-300" disabled={busy} onClick={() => setPrompt(id)}>
                  Delete
                </button>
              </>
            )}
          </div>
        ))}
      </div>
    </SettingRow>
  )
}
