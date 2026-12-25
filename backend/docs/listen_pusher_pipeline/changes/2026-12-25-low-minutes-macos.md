# Do not send the low-minutes event to macOS before the minutes are gone

`freemium_threshold_reached` is a warning sent at 180 seconds or less. Released macOS apps ignore
`remaining_seconds` and stop recording and screen capture when it arrives. The listen session now sends it
to `X-App-Platform: macos` only when nothing is left. Other clients still get the early warning.

`/v4/web/listen` no longer sends `auth_response {success: false}` before a retryable 1013 close. The browser
treats that message as a final sign-in refusal and drops the audio it is holding; on the close alone it
reconnects and sends it.
