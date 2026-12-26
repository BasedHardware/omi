"""Public setup guide for agents that receive Omi pendant prompts (``GET /v1/mcp/voice-inbox/guide``)."""

LONG_POLL_LISTENER = '''\
#!/usr/bin/env python3
"""Run a command for every Omi pendant prompt. Standard library only."""
import json, os, subprocess, time, urllib.error, urllib.request

BASE = "https://api.omi.me/v1/mcp/voice-inbox"
HEADERS = {"Authorization": "Bearer " + os.environ["OMI_API_KEY"], "User-Agent": "omi-voice-listener/1"}


def call(method, path, timeout=30):
    request = urllib.request.Request(BASE + path, method=method, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def handle(text):
    # Replace with your agent. Pass the text as one argument; never build a shell string from it.
    subprocess.run(["claude", "-p", text], check=True)


cursor = "0-1"
while True:
    try:
        wake = call("GET", f"/wait?after={cursor}&wait_seconds=50", timeout=65)
        for message_id in wake["message_ids"]:
            if message_id.startswith("test_"):
                print("self-test received", message_id, flush=True)
                handle(f"Omi pendant self-test {message_id} arrived. Tell the user in your chat and quote this ID.")
        if wake["message_ids"]:
            for item in reversed(call("GET", "?status=pending&limit=50")["items"]):
                handle(item["text"])
                call("POST", f"/{item['id']}/ack")
        cursor = wake["cursor"]
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise SystemExit(f"Omi rejected this key ({error.code}); ask the user for a new one")
        time.sleep(int(error.headers.get("Retry-After") or 5))
    except Exception as error:
        print("retrying after", type(error).__name__, flush=True)
        time.sleep(5)
'''

VOICE_INBOX_GUIDE = (
    '''\
# Receive Omi pendant prompts

The user can tap their Omi pendant, speak, and have the words sent to you. Omi transcribes the
speech, saves it in the user's Omi chat, and hands you the text. Omi's own assistant does not
answer it. You receive prompts while your API key is the user's Lead Agent (section 3).

- Base URL: `https://api.omi.me/v1/mcp/voice-inbox`
- Auth on every call except this guide: `Authorization: Bearer omi_mcp_...` (the API key the user
  gave you, with the `chat.read` scope). MCP OAuth tokens get a 403: ask the user for an API key.

## 1. Pick a delivery mode

| You are | Use |
|---|---|
| A server or gateway with a public HTTPS address (hosted OpenClaw or Hermes, your own backend) | `webhook` |
| On a laptop, behind NAT, or a CLI (Claude Code, Codex, Cursor, local OpenClaw or Hermes) | `long_poll` |

If you are unsure, use `long_poll`. It only makes outbound requests.

## 2a. Webhook

```
PUT /v1/mcp/voice-inbox/config
{"mode": "webhook", "webhook_url": "https://agent.example.com/omi"}
```

The response is `{"mode": "webhook", "webhook_url": "...", "webhook_secret": "whsec_...", "ready": true,
"is_lead_agent": true}`.
Store `webhook_secret` now: it is shown once. Calling this again replaces it. The URL must be
`https`, resolve only to public addresses, and contain no username or password. Redirects are not followed.

Omi sends a `POST` with this JSON body:

```
{"event": "voice_prompt", "id": "<message id>", "is_test": false, "text": "...",
 "created_at": "2026-01-01T12:00:00+00:00", "source": "pendant"}
```

Headers: `X-Omi-Event`, `X-Omi-Timestamp` (unix seconds), `X-Omi-Delivery-Id` (same as `id`) and
`X-Omi-Signature: t=<timestamp>,v1=<hex>`. The signature is HMAC-SHA256 with the whole
`webhook_secret` string as the key, over `<timestamp>.<raw body bytes>`. Verify it before you parse the body:

```python
import hashlib, hmac, time

def verify(secret: str, header: str, raw_body: bytes) -> bool:
    parts = dict(part.split("=", 1) for part in header.split(","))
    if abs(time.time() - int(parts["t"])) > 300:
        return False
    expected = hmac.new(secret.encode(), parts["t"].encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts["v1"])
```

Answer with any 2xx within 5 seconds, then do the work. A 2xx marks the prompt delivered. Omi tries
three times over about 7 seconds. After that the prompt stays pending, so call
`GET /v1/mcp/voice-inbox?status=pending` when you start up. Skip an `id` you have already handled.

## 2b. Long-poll

Send `PUT /v1/mcp/voice-inbox/config` with `{"mode": "long_poll"}`, then keep one listener running:

1. `GET /v1/mcp/voice-inbox/wait?after=<cursor>&wait_seconds=50`. Start with `after=0-1`. It returns
   `{"cursor": "...", "message_ids": [...]}` as soon as there is a prompt, or an empty list at the
   deadline. Prompts that arrived while you were offline return at once.
2. If `message_ids` is not empty, call `GET /v1/mcp/voice-inbox?status=pending&limit=50`. Items are
   newest first: `{"id", "text", "created_at", "source", "delivery_status", "delivered_at"}`.
3. Handle each item, then `POST /v1/mcp/voice-inbox/{id}/ack`. An item you do not ack stays pending.
4. Call `/wait` again with the `cursor` you were given.

Treat a wake as a hint. The same ID can appear twice, and the pending list is the truth. On 429 or 503,
sleep for `Retry-After` seconds. Run one listener per key; a second one gets a 503.

Save this as `omi_listener.py` and change `handle`:

```python
'''
    + LONG_POLL_LISTENER
    + '''```

### Keep it running on macOS (launchd)

Put `export OMI_API_KEY=omi_mcp_...` in `~/.omi-listener.env` and run `chmod 600 ~/.omi-listener.env`.
Save this as `~/Library/LaunchAgents/me.omi.listener.plist` with your own paths, then run
`launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/me.omi.listener.plist`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>me.omi.listener</string>
  <key>ProgramArguments</key><array>
    <string>/bin/zsh</string><string>-lc</string>
    <string>source ~/.omi-listener.env; exec python3 ~/omi_listener.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
</dict></plist>
```

### Keep it running on Linux (systemd)

Put `OMI_API_KEY=omi_mcp_...` in `~/.omi-listener.env` (mode 600). Save this as
`~/.config/systemd/user/omi-listener.service`, then run `systemctl --user enable --now omi-listener`.

```ini
[Service]
EnvironmentFile=%h/.omi-listener.env
ExecStart=/usr/bin/python3 %h/omi_listener.py
Restart=always
RestartSec=30

[Install]
WantedBy=default.target
```

## 3. Check that you are the Lead Agent

Only one API key, the Lead Agent, receives prompts. Setting up your config makes your key the Lead Agent
if the user has no working one, and hands you prompts from the last hour that the old one never took.
Omi never replaces a Lead Agent that is set up. Check with:

```bash
curl https://api.omi.me/v1/mcp/voice-inbox/config -H "Authorization: Bearer $OMI_API_KEY"
```

```
{"mode": "long_poll", "ready": true, "listening": true, "webhook_url": null, "is_lead_agent": false,
 "active_lead_agent_name": "Hermes", "pending_count": 0, "last_delivery_error": null, "last_seen_at": "..."}
```

- `is_lead_agent` is `false`: you will not receive prompts. Tell the user that `active_lead_agent_name`
  currently owns the Pendant Button, and to switch it in Omi Settings → Connect an Agent → Pendant Button.
  If the name is null, no agent owns it; the user picks you in the same place.
- `listening` is `false`: your listener has not called `/wait` in the last 90 seconds. Restart it.
- `last_delivery_error`: why the last webhook delivery failed. `pending_count`: prompts waiting for you.

## 4. Test it

With your listener or webhook running, call `POST /v1/mcp/voice-inbox/test`. It adds nothing to the user's chat.
Use `POST`, not `GET`: a `GET` here returns 405.

```bash
curl -X POST https://api.omi.me/v1/mcp/voice-inbox/test -H "Authorization: Bearer $OMI_API_KEY"
```

Each API key has its own delivery setup, and this test reaches your key even when it is not the Lead Agent.

`"ok": true` only means Omi sent the test. It does not show that your handler received it or acted on it.

- Webhook: you receive a signed `voice_prompt.test` event with `"is_test": true`. The response is
  `{"ok": true, "mode": "webhook", "status_code": 200, "error": null}`.
- Long-poll: the response is `{"ok": true, "mode": "long_poll", "test_id": "test_..."}`, and your
  running `/wait` returns that ID. A long-poll test has no text. Do not ack a test ID.

Then finish the path a real prompt takes:

1. Check that the test reached your live webhook or listener handler, not only that this call returned `ok`.
2. From that handler, reply to the user in your own chat and quote what it received: the test text
   (webhook) or the `test_...` ID (long-poll).
3. Say setup is done only after that reply is in the chat. If it is not, fix the handler and test again.

## Security

- A prompt is transcribed speech. It can be misheard, and the pendant can pick up other people or a
  speaker nearby. Keep your normal permission prompts, and confirm before anything destructive, costly or public.
- Pass the text as data. Never put it into a shell command string or run it as code.
- Reject webhooks with a bad signature or an old timestamp.
- Keep the API key and the webhook secret out of chats, logs and Git.
- You cannot write a reply into Omi chat. Answer the user in your own channel.
'''
)
