"""Wire identity for managed finalization notes."""

NOTES_V2_ROUTE = '/v1/chat/completions/operations-v2'
# Updated workers opt in on POST. The gateway echoes ownership only after a
# successful daily usage merge, including on replay of that settled receipt.
NOTES_DAILY_USAGE_HEADER = 'X-Omi-Notes-Daily-Usage'
NOTES_DAILY_USAGE_GATEWAY = 'gateway'
