"""A fake idle-close STT socket: while idle, send() accepts and holds PCM; only complete_send() reopens."""


class IdleSocket:
    idle_close_enabled = True

    def __init__(self, *, reopen_ok=True):
        self.reopen_ok = reopen_ok
        self.idle = False
        self.is_connection_dead = False
        self.sent: list[bytes] = []
        self.held = bytearray()
        self.completes = 0
        self.held_at_finish: int | None = None

    def send(self, data, *args, **kwargs):
        if self.idle:
            self.held.extend(data)
        else:
            self.sent.append(bytes(data))
        return True

    async def complete_send(self):
        self.completes += 1
        if not self.held:
            return True
        if not self.reopen_ok:
            return False
        self.sent.append(bytes(self.held))
        self.held.clear()
        self.idle = False
        return True

    def commit_send(self):
        pass

    def take_unsent_audio(self):
        data = bytes(self.held)
        self.held.clear()
        return data

    def finish(self):
        self.held_at_finish = len(self.held)
