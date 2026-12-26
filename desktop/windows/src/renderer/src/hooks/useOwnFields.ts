import { useEffect, useRef } from 'react'
import { captureSession, onAccountChange } from '../lib/ownerGuard'
import { toast } from '../lib/toast'

/**
 * For text a person types or pastes before it is sent. The fields belong to the account that
 * began to fill them: another account or a sign-out empties them through `clear`. Call the
 * returned function on every input and before every use. It gives that account's check, or
 * null (after a notice) when the fields are not, or no longer, of the account signed in now.
 */
export function useOwnFields(clear: () => void): () => (() => boolean) | null {
  const owner = useRef<(() => boolean) | null>(null)
  const drop = useRef(() => {})
  useEffect(() => {
    drop.current = () => {
      owner.current = null
      clear()
    }
  })
  useEffect(() => onAccountChange(() => drop.current()), [])
  return () => {
    if (owner.current && !owner.current()) drop.current()
    else {
      const sameOwner = owner.current ?? captureSession()
      if (sameOwner()) return (owner.current = sameOwner)
    }
    toast('Your account is still being set up', { tone: 'warn', body: 'Try again in a moment.' })
    return null
  }
}
