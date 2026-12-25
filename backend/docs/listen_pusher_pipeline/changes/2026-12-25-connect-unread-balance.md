# Do not say at connect that the minutes are gone when nobody could read them

When a listen session opens for a Plus account without managed minutes, the server sends
`freemium_threshold_reached` with `remaining_seconds: 0` and a push notification. A balance that could not be
read (`allowance_unavailable`, `usage_invalid`) looked the same as a used-up one.

| Server sends | Released macOS app |
|---|---|
| the event, with any `remaining_seconds` | shows the usage popup, stops recording and screen capture, and stays stopped for at least 10 minutes; only a user with their own keys is spared |
| nothing | goes on recording |

The event and the notification are now withheld at connect while the balance is unread, for every client.
Funding does not change: the session still opens without managed minutes and the usage refresh reads the balance
again about a minute later. If it was used up after all, that refresh sends the event.

The Go listen service sends no such event, so it has nothing to change here.
