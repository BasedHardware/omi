# Distinguishing memory verification failures

On a failed owner memory list, the `read_unavailable` warning includes
`exception_class` from the existing walk through explicit exception causes.
Only the class name is added. Messages and malformed reference values stay
out of the warning. A retry can produce another warning on the same request.

- `InvalidConversationReference` means a reference failed validation. Check
  which lookup rejected it before attributing it to a memory row.
- `MarkerReadUnavailable` can indicate an inconsistent marker response.
  A wrapped provider failure can instead name a class such as `ServiceUnavailable`.
- `failure=evidence_window_limit` means the recording scan used all of its
  allowed pages without covering every window. No exception is needed to
  reach that limit.

The HTTP handler's `conversation check unavailable` warning names the outer
exception. Match warnings by request when comparing the two. Disclosure,
response status, retries and read limits are unchanged.
