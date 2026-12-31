# Streaming chat

> Historical design. SCA-10981 removed the mobile handler. Only the desktop stream and the reply types used by the session store remain.

This unmounted slice implements the two streaming POST responses in [chat core](../chat-core/DESIGN.md). No production gateway or tool bindings are provided.

## Implicit state

The apix shell owns authentication, rate limits, deletion admission and stream lifetime. The gateway owns model selection and assembles complete tool arguments. It delivers serial callbacks with backpressure. Mobile carries the request and prior assistant calls and results through at most 25 rounds and 25 tool calls in 150 seconds. Tools must authorize the owner, observe their individual contexts and return synchronously. Desktop sends calls to the client and leaves journaling to desktop save.

Mobile resolves an explicit session before generation. A fenced transaction reads owner protection and session links, encrypts enhanced text and creates a separate document keyed independently of the public ID. The terminal response carries plaintext only on the owner stream. The clock and ID source are injected.

This slice does not implement admission billing, implicit session acquisition, human-message writes, retrieval or provider adapters, desktop nonstreaming replies or device-result registration. Those integrations must be reviewed before mounting.

## Crash and race table

| Point | Outcome |
| --- | --- |
| Disconnect during generation or tool work | Request cancellation reaches the current synchronous dependency. No background producer remains in this unit. |
| Tool error or deadline | Return a bounded diagnostic to the next round. Never replay side effects here. |
| Gateway failure | Mobile keeps visible text or emits a canned error and reply. Desktop emits a sanitized error and terminator. |
| Owner deletion or storage fault | Fencing prevents a refused write. Mobile emits an in-memory reply with fresh identity and returns the failure to the shell. |
| Session removed during generation | Save the reply without recreating the session. Concurrent link updates retry transactionally. |
| Disconnect after commit | History may contain the reply even if the client missed the final frame. |
