# Request to `internal/platform/apix` (lane gp-01): what the desktop unit needs from the shell

From lane gp-43 (`internal/api/desktop`, design only), against apix on `go-port/integration` `86d97bfbbd9`. Items 2, 4, 6 and 8 repeat the gateway lane's requests (`docs/ports/gateway/requests/apix-gateway-shell.md`); one answer serves both.

Status: open

| # | What | Why | Proposed | Until then |
| --- | --- | --- | --- | --- |
| 1 | A catch-all path parameter whose value may contain `/` and `:` | `POST /v1/proxy/gemini/{path:path}` carries `models/<model>:<action>` (`routers/desktop_proxy.py:1456,160-170`) | a trailing `{path...}` segment, delivered raw, unescaped once | the routes cannot mount |
| 2 | Typed credential headers the handler may read | BYOK keys arrive as `x-byok-openai`, `x-byok-anthropic`, `x-byok-gemini`, `x-byok-openrouter` and `x-byok-deepgram` (`utils/byok.py:99-105`); `Policy.Headers` refuses credential headers | the result of the G3 fence: `Call.BYOK() map[Provider]Secret`, holding only keys that validated, never logged | the money routes cannot serve BYOK |
| 3 | Confirm that a handler can end in the shell's existing silent `499` (`ReasonClientClosed`, `respond.go:15`, `pipeline.go:230`) when **it** detects the disconnect in the middle of a provider call | Python answers a detected disconnect with a `499` body that nobody reads (`desktop_proxy.py:1305-1314`); only the recorded status matters | a sentinel error, `apix.ErrClientClosed`, that the pipeline maps to the silent reply | the handler returns the context error, which counts as `ReasonClientClosed` only if the shell already saw the disconnect |
| 4 | A raw body and `text/plain` | `/.well-known/apple-developer-domain-association.txt` is an empty `text/plain` body; proxy bodies are finished bytes | `Output.Raw` (exists) | — |
| 5 | Unauthenticated routes that must **never** answer 401 | The Agent VM tombstones (`routers/desktop_agent_vm.py:10-25`): released clients sign the user out on any 401 there | `AuthNone` + `GateNone`, plus a mount assertion that no middleware on these paths can produce a 401 | — |
| 6 | Per-route body caps of 16 MiB (chat) and 5 MiB (proxy), enforced while streaming the body as well as from `Content-Length` | `desktop_chat.py:213-244`, `utils/llm/desktop_proxy_lifetime.py:20-40` | `Policy.MaxBodyBytes` (exists); confirm it counts streamed bytes | — |
| 7 | A deadline class `desktop_proxy` of 90 s | `DesktopProxyDeadlineMiddleware` (`desktop_proxy_lifetime.py:14,315-334`); `TimeoutStream` is not the same budget | `TimeoutDesktopProxy TimeoutClass`, with its duration from config | `TimeoutStream` |
| 8 | An after-flush hook with a cancellation-detached `Call` | The quota and usage tx for a streamed turn runs after the last byte, and must run when the client has left | the gateway's item 8 | the tx runs before the response for non-stream routes; streaming waits |
| 9 | An SSE writer that can emit a final error event after partial output | Both the proxy and chat streams end a failed stream with a typed `data:` frame (`desktop_proxy.py:746-748`, `desktop_chat.py:1593-1650`) | `StreamWriter` (exists); confirm a write after an upstream error is allowed | — |
