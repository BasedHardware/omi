# Request: a plain body and a reason on `apix.Output`

To: `gp-01-apix`. From: `gp-15-authsession`.

**What.**

```go
type Output struct {
    ...
    // Raw is a body sent as it is, with the Content-Type from Header. Body must be nil.
    Raw []byte
    // Reason is recorded for this response in place of ReasonOK. It must be declared.
    Reason Reason
}
```

**Why.** Two routes of this unit answer with HTML (`auth_callback.html`,
`auth_link_expired.html`), and one answers 307 with no body. `Output.Body` is JSON, so the
pages go out through `Output.Stream` as one write (`wire.go`, `htmlBody`). That works, but a
8 KB page is not a stream: it should have a `Content-Length`, and the shell should not treat
it by the streaming rules (time to first byte, `Config.StreamMax`).

The reason: the expired-link page is a refusal (status 400, declared reason
`legacy_client_page`) that is not an `*apix.Error`, because an `Error` is always
`{"detail": ...}`. Without `Output.Reason` the shell has no way to count it apart from a
served request.

**Until then.** Pages are streamed, and `legacy_client_page` is declared but can only be
recorded once the field exists.
