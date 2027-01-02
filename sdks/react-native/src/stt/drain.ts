/**
 * Send the engine's end-of-audio frame, then close the socket. With a positive
 * `drainTimeoutMs` the socket stays open for the server's final transcripts
 * until the server closes it or the deadline passes.
 */
export function finalizeAndClose(
  ws: WebSocket,
  frame: string,
  drainTimeoutMs = 0
): void {
  let finished = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const finish = () => {
    if (finished) return;
    finished = true;
    if (timer !== undefined) clearTimeout(timer);
    try {
      ws.close();
    } catch {
      // ignore
    }
  };
  const previousClose = ws.onclose;
  ws.onclose = (event) => {
    finish();
    if (typeof previousClose === 'function') previousClose.call(ws, event);
  };
  let sent = false;
  try {
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(frame);
      sent = true;
    }
  } catch {
    // The frame is best-effort; still tear down the socket.
  }
  if (!sent || finished || drainTimeoutMs <= 0) {
    finish();
    return;
  }
  timer = setTimeout(finish, drainTimeoutMs);
}
