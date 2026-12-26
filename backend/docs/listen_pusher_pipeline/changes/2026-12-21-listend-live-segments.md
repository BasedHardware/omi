# Local Go live transcript differential

[The replay adapter](../../../../backend-go/internal/adapters/listenlive/README.md)
compares native Go commits with the Python live writer. It checks the
shared recovery lease, receipt and transcript encryption, speaker scopes,
capture windows, Home invalidation and redacted WebSocket deltas. Text
and lease updates leave the lifecycle epoch unchanged.

The recovery lease allows matching sockets to renew it. Live producer
exclusivity across Go and Python remains unresolved. This change admits
no sockets, sends no provider traffic and changes no archive, custody,
batch, pusher or production state. Rollback is a revert.
