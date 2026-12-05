# MIND for Omi (self-hosted)

Saves every Omi conversation into your own [MIND](https://m-i-n-d.ai), the
persistent memory and knowledge graph your AI agents share (Claude, Cursor,
Daebot, the MIND app). Each conversation becomes a private MIND entry with its
summary, action items and transcript, so any MIND-connected agent can recall it later.

Don't want to host anything? Use the hosted app at
https://omi-mind.vercel.app ([source](https://github.com/theastraway/omi-mind)).

## Features

- Memory-creation trigger: one MIND entry per Omi conversation
- Summary, action items and a speaker-labelled transcript (capped at 20k characters)
- Tags by Omi category and folder; discarded conversations are skipped
- Every delivery must carry your shared secret (`?token=`); requests without it get `401`.
  The secret is part of the URL, so turn off or restrict access logs on your server and any reverse proxy
- Only uids on `OMI_ALLOWED_UIDS` are accepted; everyone else gets `{"status": "ignored"}`
- Request bodies are read in a stream and cut off at 1 MB; MIND calls time out after 10 s
- Retried deliveries (same `Idempotency-Key` header, which Omi's webhook sender sets, or the identical
  conversation) return the
  existing entry instead of saving a duplicate (kept in memory, per process)

## How it works

Omi POSTs the conversation to `/webhook/memory?token=<secret>&uid=<uid>`. The app checks
the secret and the uid, formats the conversation and
calls `POST https://m-i-n-d.ai/developer/v1/entries` with your MIND key.
`/setup/status?uid=<uid>` returns `{"is_setup_completed": true}` for allowed uids.

## Setup

### Prerequisites

- Python 3.12
- A MIND account and API key (free): m-i-n-d.ai → Settings → Developer → API Keys

### Installation

1. `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and fill in your values
3. `uvicorn main:app --env-file .env --host 0.0.0.0 --port 8000` (the app reads only
   process environment variables; `--env-file` loads them, or use
   `docker build -t omi-mind . && docker run --env-file .env -p 8000:8000 omi-mind`)
4. Expose it over HTTPS (any host, or a tunnel such as ngrok)

### Environment variables

| Variable | Description |
|----------|-------------|
| `MIND_API_KEY` | Your MIND API key (starts with `mind_`) |
| `OMI_ALLOWED_UIDS` | Comma-separated Omi user ids allowed to write to this MIND |
| `OMI_WEBHOOK_SECRET` | Long random string that must appear as `?token=` on the webhook URL (`openssl rand -hex 32`) |
| `MIND_BASE_URL` | Optional, defaults to `https://m-i-n-d.ai` |

## Registering with Omi

In the Omi app: **Explore → Create an App → Integration**, trigger
**Memory Creation**, webhook URL `https://<your-host>/webhook/memory?token=<OMI_WEBHOOK_SECRET>`,
setup completed URL `https://<your-host>/setup/status`. Omi appends `uid=<uid>` to both
URLs itself, so don't add it. Keep the app private: this server writes every allowed
uid's conversations into the one MIND account behind `MIND_API_KEY`, so don't share it
with other people. For several users, each should run their own instance, or use the
hosted app above, which stores a separate MIND key per Omi account.

## Usage

Talk as usual. When Omi finishes a conversation it appears in your MIND within
seconds; ask any MIND-connected agent "what did we decide in yesterday's standup?"

## Tests

```bash
python3 test_main.py                              # stdlib-only tests (what repo CI runs)
pip install -r requirements.txt && python3 test_main.py   # adds the HTTP tests
MIND_E2E_API_KEY=<a real mind_ key for a test account> python3 test_main.py  # adds a live round trip
```

## License

MIT
