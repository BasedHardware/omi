"""One disposable shadow per Python socket. Only the background task touches shadow I/O."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import struct
import sys
from urllib.parse import urlencode, urlsplit, urlunsplit

import websockets.legacy.client as websockets

from utils.executors import start_background_task

logger = logging.getLogger(__name__)


class WindowDigest:
    """Stream F4 window contents without retaining PCM or logging individual hashes."""

    def __init__(self, rate: int, timeline: bool, key: bytes):
        self.rate, self.timeline, self.key = rate, timeline, key
        self.chain = hashlib.sha256()
        self.pcm = hashlib.sha256()
        self.cid = b''
        self.end: float | None = None
        self.windows = self.samples = self.sequence = self.frames = self.size = 0
        self.gap = self.saw103 = False

    def cut(self):
        if not self.size:
            return
        self.chain.update(hmac.digest(self.key, self.cid, 'sha256'))
        self.chain.update(struct.pack('>QQ', self.sequence - self.frames, self.size))
        self.chain.update(self.pcm.digest())
        self.chain.update(bytes([self.gap]))
        self.windows += 1
        self.samples += self.size
        self.frames = self.size = 0
        self.pcm = hashlib.sha256()

    def accept(self, frame: bytes):
        op = struct.unpack_from('<I', frame)[0]
        if op == 103:
            self.saw103 = True
            if frame[4:] != self.cid:
                self.cut()
                self.cid = frame[4:]
            self.end = None
        elif op == 104:
            notice = json.loads(frame[4:])
            if notice.get('byok_keys'):
                raise ValueError('credential-bearing control')
            if notice.get('conversation_id') and notice.get('record_close_only') is not True:
                self.cut()
        elif op == 101:
            start = struct.unpack_from('<d', frame, 4)[0]
            pcm = memoryview(frame)[12:]
            delta = start - self.end if self.timeline and self.end is not None else 0
            if self.end is not None and delta < -0.001:
                if start + len(pcm) / (2 * self.rate) <= self.end + 0.001:
                    return
                pcm = pcm[int(-delta * self.rate) * 2 :]
                start = self.end
            self.end = start + len(pcm) / (2 * self.rate)
            if not pcm:
                return
            if len(pcm) % 2:
                raise ValueError('invalid PCM16')
            if delta > 0.001 or self.frames == 4096:
                self.cut()
            if not self.frames:
                self.gap = delta > 0.002
            self.pcm.update(pcm)
            self.size += len(pcm) // 2
            self.frames += 1
            self.sequence += 1
            if self.size >= self.rate * 60:
                self.cut()


class MirrorSocket:
    def __init__(self, primary, url, headers, digest, mirror_id, reconnect):
        self.primary = primary
        self.mirror_id = mirror_id
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue(64)
        self.pending = 0
        self.stopped = False
        self.task = start_background_task(self._run(url, headers, digest, mirror_id, reconnect), name='custody-mirror')

    def __getattr__(self, name):
        return getattr(self.primary, name)

    async def send(self, frame):
        await self.primary.send(frame)
        self._offer(frame)

    async def close(self, *args, **kwargs):
        self._offer(None)
        return await self.primary.close(*args, **kwargs)

    def _offer(self, frame):
        if self.stopped or self.task.done():
            return
        try:
            if frame is None:
                self.stopped = True
                self.queue.put_nowait(None)
            else:
                # Transcripts and speaker samples carry no custody signal.
                if struct.unpack_from('<I', frame)[0] in (102, 105):
                    return
                self.pending += len(frame)
                if self.pending > 4 << 20:
                    raise asyncio.QueueFull
                self.queue.put_nowait(bytes(frame))
        except Exception:
            self.stopped = True
            self.task.cancel()
            logger.warning('event=custody_mirror_drop reason=queue mirror_id=%s', self.mirror_id)

    async def _run(self, url, headers, digest, mirror_id, reconnect):
        try:
            async with websockets.connect(
                url, extra_headers=headers, open_timeout=3, close_timeout=1, compression=None
            ) as shadow:
                while (frame := await asyncio.wait_for(self.queue.get(), 120)) is not None:
                    self.pending -= len(frame)
                    digest.accept(frame)
                    await asyncio.wait_for(shadow.send(frame), 3)
            digest.cut()
            # Pure JSON stdout row: the stdout INFO sampling rule keeps it as jsonPayload.
            sys.stdout.write(
                json.dumps(
                    {
                        'event': 'custody_mirror',
                        'mirror_id': mirror_id,
                        'windows': digest.windows,
                        'samples': digest.samples,
                        'digest': digest.chain.hexdigest(),
                        'saw103': int(digest.saw103),
                        'reconnect': int(reconnect),
                    }
                )
                + '\n'
            )
            sys.stdout.flush()
        except Exception:
            logger.warning('event=custody_mirror_drop reason=transport mirror_id=%s', mirror_id)
        finally:
            self.stopped = True
            while not self.queue.empty():
                self.queue.get_nowait()


def attach_mirror(primary, endpoint, uid, rate, kind, timeline, close_protocol, reconnect):
    try:
        host = urlsplit(endpoint)
        if host.scheme not in ('http', 'https') or not host.netloc or host.query or host.fragment:
            raise ValueError('invalid shadow endpoint')
        mirror_id = secrets.token_hex(16)
        key = secrets.token_bytes(32)
        params = dict(sample_rate=rate, client_kind=kind, mirror_id=mirror_id)
        if timeline is not None:
            params['audio_timeline'] = timeline
        if close_protocol is not None:
            params['record_close_protocol'] = close_protocol
        url = urlunsplit(
            (
                'wss' if host.scheme == 'https' else 'ws',
                host.netloc,
                host.path.rstrip('/') + '/v1/trigger/mirror',
                urlencode(params),
                '',
            )
        )
        headers = {'X-Mirror-Key': key.hex(), 'X-Mirror-Owner': uid}
        if secret := os.getenv('PUSHER_SHARED_SECRET'):
            headers['X-Pusher-Secret'] = secret
        return MirrorSocket(primary, url, headers, WindowDigest(rate, timeline == 2, key), mirror_id, reconnect)
    except Exception:
        logger.warning('event=custody_mirror_drop reason=setup')
        return primary
