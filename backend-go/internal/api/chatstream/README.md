# Desktop chat streaming

Only tests mount the desktop stream. `TestDesktopStream` compares the wire
bytes with the Python fixture, including client tool forwarding.
`TestDesktopFailure` covers terminal failures. The session store uses
`Messages` and `Reply` independently of any mobile HTTP handler.
