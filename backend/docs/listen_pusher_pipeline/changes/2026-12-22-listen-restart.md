# Listen restart handshakes

SCA-10428 changes the [rolling-update socket drain](../live-listen.md#rolling-update-socket-drain). Serial handshake waits delayed healthy sessions. In a synthetic passthrough run the client received 1012 but saw TCP EOF before it could echo the close. Listen now schedules independent closes and listend reads the echo. No traffic, rollout cap or Pusher change.

Release should measure a full active roll retiring fixed pods and check partial-response 502s, reconnects, drops and recovery separately. Roll back via a reviewed revert restoring the previous images and chart.
