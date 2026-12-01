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
- Only uids on `OMI_ALLOWED_UIDS` are accepted; everyone else gets `{"status": "ignored"}`
- Bounded request size and MIND API timeout

## How it works

Omi POSTs the conversation to `/webhook/memory?uid=<uid>`. The app formats it and
calls `POST https://m-i-n-d.ai/developer/v1/entries` with your MIND key.
`/setup/status?uid=<uid>` returns `{"is_setup_completed": true}` for allowed uids.

## Setup

### Prerequisites

- Python 3.12
- A MIND account and API key (free): m-i-n-d.ai → Settings → Developer → API Keys

### Installation

1. `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and fill in your values
3. `uvicorn main:app --host 0.0.0.0 --port 8000` (or `docker build -t omi-mind . && docker run --env-file .env -p 8000:8000 omi-mind`)
4. Expose it over HTTPS (any host, or a tunnel such as ngrok)

### Environment variables

| Variable | Description |
|----------|-------------|
| `MIND_API_KEY` | Your MIND API key (starts with `mind_`) |
| `OMI_ALLOWED_UIDS` | Comma-separated Omi user ids allowed to write to this MIND |
| `MIND_BASE_URL` | Optional, defaults to `https://m-i-n-d.ai` |

## Registering with Omi

In the Omi app: **Explore → Create an App → Integration**, trigger
**Memory Creation**, webhook URL `https://<your-host>/webhook/memory`, setup
completed URL `https://<your-host>/setup/status`. Keep it private unless you
host it for others.

## Usage

Talk as usual. When Omi finishes a conversation it appears in your MIND within
seconds; ask any MIND-connected agent "what did we decide in yesterday's standup?"

## Tests

```bash
python3 test_main.py                              # unit tests
MIND_E2E_API_KEY=mind_test_key python3 test_main.py  # adds a live round trip
```

## License

MIT
