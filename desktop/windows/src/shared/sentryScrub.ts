// Shared by the main and renderer beforeSend hooks. Exception messages can
// quote arbitrary input, including text without obvious identifiers.

const EMAIL_RE = /[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/g

/** Replace any email-looking substrings with a placeholder. */
export function scrubEmails(text: string): string {
  return text.replace(EMAIL_RE, '[email]')
}

// The subset of a Sentry event we touch. Loosely typed so we don't depend on the
// SDK's types here (Sentry's Event is structurally compatible at the call site).
type ScrubbableEvent = {
  message?: string
  exception?: { values?: Array<{ value?: string }> }
}

/** Keep exception type and stack, omitting both copies of the error text. */
export function scrubEventPii<T extends ScrubbableEvent>(event: T): T {
  const values = event.exception?.values
  if (values?.length) {
    delete event.message
    for (const value of values) delete value.value
  } else if (typeof event.message === 'string') {
    event.message = scrubEmails(event.message)
  }
  return event
}
