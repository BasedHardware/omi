# Captain integration

Register `mountUserNotifications` in parityd and run mountgen for apid. Register the routes and corpus in the shared parity metadata. The Go mount needs only the existing document-store dependency.

Decide how the shared shell will preserve the analytics-only `Push Token Status` event from backend/routers/notifications.py:53–61. Go currently performs no analytics egress. Include auth lifecycle effects and the extra fenced read in parity accounting.
