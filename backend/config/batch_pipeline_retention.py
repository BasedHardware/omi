"""Shared staged-audio lifecycle and safe input-expiry margins; no runtime IO."""

LIFECYCLE_DAYS = 60
LIFECYCLE_SECONDS = LIFECYCLE_DAYS * 86400
WARNING_SECONDS = (LIFECYCLE_DAYS - 9) * 86400
TERMINAL_SECONDS = (LIFECYCLE_DAYS - 1) * 86400

# The two folders under batch-pipeline/<namespace>/ that hold Go session audio, with the same layout below them.
# The bucket deletes the first by age. The second is for audio that waits, and has no age rule. Audio moves only from
# the first to the second, so list them in this order: a file that is copied between the two lists is then seen twice,
# never missed. Go has the same names in SessionRoots (backend-go/internal/adapters/batchobjects/session.go).
SESSION_AUDIO_FOLDERS = ('session-staging', 'session-waiting')
