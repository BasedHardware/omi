import { Modal } from '../ui/Modal'

/** Asks before sign-out deletes recordings that have no cloud copy. Esc and an outside
 *  click keep the user signed in. `count` is null when it could not be read. */
export function SignOutDialog({
  count,
  onKeep,
  onDelete
}: {
  count: number | null
  onKeep: () => void
  onDelete: () => void
}): React.JSX.Element {
  const them = count === 1 ? 'it' : 'them'
  return (
    <Modal
      open
      onOpenChange={(next) => {
        if (!next) onKeep()
      }}
      title="Some recordings aren’t saved to your account"
      footer={
        <>
          <button onClick={onDelete} className="btn-danger">
            Sign out and delete
          </button>
          <button onClick={onKeep} autoFocus className="btn-primary">
            Keep me signed in
          </button>
        </>
      }
    >
      <p>
        {count === null
          ? 'This computer may have recordings that'
          : count === 1
            ? '1 recording on this computer'
            : `${count} recordings on this computer`}{' '}
        {count === 1 ? 'hasn’t' : 'haven’t'} been uploaded to Omi. Signing out deletes {them} for
        good.
      </p>
    </Modal>
  )
}
