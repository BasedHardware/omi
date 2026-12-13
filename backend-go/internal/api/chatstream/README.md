# Chat streaming

This unit is dark. Only tests mount its routes.

- TestGoldenStreams compares mobile and desktop bytes, including the final message, against fixtures derived from Python chat_turn, agentic and desktop_chat. It checks mobile tool history and desktop client tool forwarding.
- TestFlushAndDisconnect waits for each chunk before permitting progress and observes both blocked dependencies and the handler exit.
- TestToolTimeoutAndBound checks per-call deadlines and termination of a repeating gateway.
- TestStreamReplyHistory exercises the owner-fenced adapter and encrypted history on Firestore.

- TestDeviceFrame checks device authorization and Python JSON spacing. TestFailedFlushStopsGeneration and TestDesktopFailure cover terminal failures.
