# Phone calls parity registration

The captain registers `phone-calls` with case-only mounting. Its Go factory
uses the loopback Twilio stub and synthetic credentials.

The recorder still needs loopback Twilio SDK wiring and a frozen
`time.time()` for token claims. The Python recorder and Go runner both
need to preserve `when.text` bytes and content type for signed forms and
multipart requests. Keep those cases pending until recorded through that
path. The 33 admitted goldens cover the recorded subset.
