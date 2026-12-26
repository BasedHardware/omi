"""Loopback Dart VM service transport and power-gym profile reduction."""
import base64
from collections import Counter, defaultdict
import hashlib
import ipaddress
import json
import os
import socket
import struct
from urllib.parse import urlsplit


class RpcError(RuntimeError):
    pass


class VmService:
    """The VM service uses authenticated JSON-RPC over RFC 6455."""

    def __init__(self, uri, timeout=10):
        url = urlsplit(uri)
        host = '127.0.0.1' if url.hostname == 'localhost' else url.hostname
        if (url.scheme not in ('http', 'ws') or not host or not ipaddress.ip_address(host).is_loopback
                or url.port is None or url.username or url.password or url.query or url.fragment):
            raise ValueError('expected a loopback Dart VM service URI without userinfo or query')
        endpoint = url.path.rstrip('/')
        endpoint = endpoint if endpoint.endswith('/ws') else endpoint + '/ws'
        self.socket = socket.create_connection((host, url.port), timeout=timeout)
        self.reader = self.socket.makefile('rb')
        self.events = []
        self.request_id = 0
        try:
            token = base64.b64encode(os.urandom(16)).decode()
            self.socket.sendall((f'GET {endpoint} HTTP/1.1\r\nHost: {url.netloc}\r\n'
                                 'Upgrade: websocket\r\nConnection: Upgrade\r\n'
                                 f'Sec-WebSocket-Key: {token}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
            status = self.reader.readline(8192).split()
            headers = {}
            for _ in range(100):
                line = self.reader.readline(8192)
                if line == b'\r\n':
                    break
                name, sep, value = line.partition(b':')
                if not sep:
                    raise RpcError('invalid VM service WebSocket response')
                headers[name.lower()] = value.strip()
            expected = base64.b64encode(hashlib.sha1(
                (token + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
            if status[1:2] != [b'101'] or headers.get(b'sec-websocket-accept') != expected:
                raise RpcError('VM service WebSocket handshake failed')
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.reader.close()
        self.socket.close()

    def _send(self, opcode, payload):
        mask = os.urandom(4)
        length = len(payload)
        if length < 126:
            header = bytes([0x80 | opcode, 0x80 | length])
        elif length < 65536:
            header = struct.pack('!BBH', 0x80 | opcode, 0x80 | 126, length)
        else:
            header = struct.pack('!BBQ', 0x80 | opcode, 0x80 | 127, length)
        self.socket.sendall(header + mask + bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload)))

    def _read(self, length):
        data = self.reader.read(length)
        if len(data) != length:
            raise RpcError('VM service WebSocket closed')
        return data

    def _receive(self):
        message = bytearray()
        opcode = None
        while True:
            first, second = self._read(2)
            final, code = first & 0x80, first & 0x0f
            if first & 0x70 or second & 0x80:
                raise RpcError('unexpected reserved or masked VM service frame')
            length = second & 0x7f
            if length in (126, 127):
                length = int.from_bytes(self._read(2 if length == 126 else 8), 'big')
            if len(message) + length > 128 * 1024 * 1024:
                raise RpcError('VM service response exceeds 128 MiB')
            payload = self._read(length)
            if code == 8:
                raise RpcError('VM service WebSocket closed')
            if code == 9:
                self._send(10, payload)
                continue
            if code == 10:
                continue
            if code == 1 and opcode is None:
                opcode = code
            elif code != 0 or opcode is None:
                raise RpcError('invalid VM service WebSocket data frame')
            message.extend(payload)
            if final:
                return json.loads(message)

    def call(self, method, **params):
        self.request_id += 1
        self._send(1, json.dumps({'jsonrpc': '2.0', 'id': self.request_id, 'method': method, 'params': params}).encode())
        while True:
            message = self._receive()
            if message.get('method') == 'streamNotify':
                self.events.append(message['params'])
            elif message.get('id') == self.request_id:
                if 'error' in message:
                    raise RpcError(f'{method}: {message["error"].get("message", "RPC error")}')
                result = message.get('result', {})
                if result.get('type') == 'Sentinel':
                    raise RpcError(f'{method}: {result.get("kind", "isolate unavailable")}')
                return result


def top_functions(profiles, source_line=lambda *_: None):
    """Merge sample stacks by source identity and count recursive frames once."""
    exclusive, inclusive = Counter(), Counter()
    references = {}
    sample_count = 0
    for isolate, profile in profiles:
        keys = []
        for function in profile.get('functions', []):
            ref = function.get('function')
            ref = ref if isinstance(ref, dict) else {'name': str(ref or '')}
            if function.get('kind') not in (None, 'Dart') or ref.get('kind') in ('Native', 'Tag'):
                keys.append(None)
                continue
            location = ref.get('location') or {}
            script = location.get('script') or {}
            uri = script.get('uri') or function.get('resolvedUrl') or ''
            owner = (ref.get('owner') or {}).get('name')
            name = ref.get('qualifiedName') or ref.get('name') or '(unnamed)'
            if owner and not name.startswith(owner + '.'):
                name = owner + '.' + name
            key = (name, uri, location.get('tokenPos'), location.get('line'))
            references[key] = (isolate, location)
            keys.append(key)
        for sample in profile.get('samples', []):
            stack = sample.get('stack', [])
            if not stack:
                continue
            sample_count += 1
            frames = [keys[index] for index in stack]
            if frames[0] is not None:
                exclusive[frames[0]] += 1
            inclusive.update({key for key in frames if key is not None})

    ranked = sorted(inclusive, key=lambda k: (-exclusive[k], -inclusive[k], k[0], k[1], k[2] or -1))[:10]
    return sample_count, [
        {'function_name': name, 'script_uri': uri or None,
         'line': line or source_line(*references[key]),
         'exclusive_pct': round(100 * exclusive[key] / sample_count, 4),
         'inclusive_pct': round(100 * inclusive[key] / sample_count, 4)}
        for key in ranked for name, uri, _token, line in [key]
    ]


def allocation_key(member):
    ref = member.get('class') or {}
    library = (ref.get('library') or {}).get('uri')
    return ref.get('name', '(unnamed)'), library or ''


def allocations(profiles, baselines=()):
    classes = defaultdict(Counter)
    usage = Counter()
    baseline_pool = iter(baselines)
    tracked_groups = 0
    group_count = 0
    for profile in profiles:
        group_count += 1
        baseline = next(baseline_pool, {})
        previous = {allocation_key(m): m for m in baseline.get('members', [])}
        members = profile.get('members', [])
        # Some Dart VMs expose the current heap in both fields. The live
        # counter can shrink on GC and cannot quantify allocation churn.
        cumulative = any(m.get('accumulatedSize', -1) > m.get('bytesCurrent', -1) >= 0 for m in members)
        cumulative = cumulative and all(
            m.get('accumulatedSize', -1) >= previous.get(allocation_key(m), {}).get('accumulatedSize', 0)
            for m in members if m.get('accumulatedSize', -1) >= 0)
        tracked_groups += cumulative
        for key in ('heapUsage', 'externalUsage'):
            amount = (profile.get('memoryUsage') or {}).get(key)
            if isinstance(amount, int):
                usage[key] += amount
        for member in members:
            key = allocation_key(member)
            old = previous.get(key, {})
            live = member.get('bytesCurrent', -1)
            if live >= 0:
                classes[key]['live_bytes'] += live
                classes[key]['live_growth_bytes'] += live - max(old.get('bytesCurrent', 0), 0)
            if cumulative:
                for field in ('accumulatedSize', 'instancesAccumulated'):
                    value = member.get(field, -1)
                    if value >= 0:
                        classes[key][field] += max(0, value - max(old.get(field, 0), 0))
    known = group_count > 0 and tracked_groups == group_count
    rank = 'accumulatedSize' if known else 'live_growth_bytes'
    top = sorted(classes, key=lambda key: (-classes[key][rank], key))[:10]
    return {
        'alloc_bytes': sum(c['accumulatedSize'] for c in classes.values()) if known else None,
        'allocator_metric': 'allocated_bytes' if known else 'live_growth_bytes',
        'heap_used_bytes': usage.get('heapUsage'),
        'heap_external_bytes': usage.get('externalUsage'),
        'allocators': [
            {'class_name': name, 'library_uri': library or None,
             'allocated_bytes': classes[(name, library)].get('accumulatedSize') if known else None,
             'live_bytes': classes[(name, library)].get('live_bytes'),
             'live_growth_bytes': classes[(name, library)].get('live_growth_bytes'),
             'instances_allocated': classes[(name, library)].get('instancesAccumulated') if known else None}
            for name, library in top if classes[(name, library)][rank] > 0
        ],
    }


def gc_metrics(events):
    gc = [item['event'] for item in events if item.get('streamId') == 'GC' and item['event'].get('kind') == 'GC']
    # The private GC stream varies by VM. Prefer an event's explicit duration
    # or start/end in microseconds. Heap-space time fields are cumulative.
    pauses = []
    for event in gc:
        if 'durationMicros' in event:
            pauses.append(event['durationMicros'] / 1000)
        elif 'startTime' in event and 'endTime' in event:
            pauses.append((event['endTime'] - event['startTime']) / 1000)
    return {'gc_count': len(gc), 'gc_ms': round(sum(pauses), 6) if len(pauses) == len(gc) else None}


def gc_timeline_pause(trace_events):
    """Total duration of completed outer GC windows, without child-thread double counting."""
    collectors = {'CollectNewGeneration', 'CollectOldGeneration'}
    begins, spans = defaultdict(list), []
    for event in trace_events:
        if event.get('cat') != 'GC' or event.get('name') not in collectors:
            continue
        key = (event.get('pid'), event.get('tid'), event['name'])
        if event.get('ph') == 'B':
            begins[key].append(event['ts'])
        elif event.get('ph') == 'E' and begins[key]:
            spans.append((begins[key].pop(), event['ts']))
        elif event.get('ph') == 'X':
            spans.append((event['ts'], event['ts'] + event['dur']))
    if not spans:
        return None
    total = 0
    last_end = 0
    for start, end in sorted(spans):
        total += max(0, end - max(start, last_end))
        last_end = max(end, last_end)
    return round(total / 1000, 6)


def isolate_changes(events, initial):
    started = [item['event']['isolate'] for item in events if item.get('streamId') == 'Isolate'
               and item['event'].get('kind') == 'IsolateStart'
               and item['event'].get('isolate', {}).get('id') not in initial]
    return {'isolate_spawns': len(started), 'spawned_isolates': [item.get('name') for item in started],
            # Flutter gives some compute workers caller-selected debug labels.
            # An isolate start alone cannot identify the calling API.
            'compute_calls': None}


class ProfileWindow:
    def __init__(self, service, reset=True):
        self.service = service
        self.streams = set()
        self.errors = []
        self.scripts = {}
        self.origin = service.call('getVMTimelineMicros')['timestamp'] if reset else 0
        initial_entries = service.call('getVM').get('isolates', [])
        self.initial = {entry['id'] for entry in initial_entries}
        self.initial_groups = {entry.get('isolateGroupId', entry['id']) for entry in initial_entries}
        self.allocation_baselines = {}
        self.timeline_has_gc = False
        if reset:
            flags = self._call('getVMTimelineFlags') or {}
            streams = flags.get('recordedStreams', [])
            self.timeline_has_gc = 'GC' in streams or (
                'GC' in flags.get('availableStreams', []) and
                self._call('setVMTimelineFlags', recordedStreams=[*streams, 'GC']) is not None)
            for stream in ('GC', 'Isolate'):
                if self._call('streamListen', streamId=stream) is not None:
                    self.streams.add(stream)
            for entry in initial_entries:
                group = entry.get('isolateGroupId', entry['id'])
                if group in self.allocation_baselines:
                    continue
                baseline = self._call('getAllocationProfile', isolateId=entry['id'], reset=True)
                if baseline is not None:
                    self.allocation_baselines[group] = baseline
            # Exclude the profile setup work from sampled CPU.
            self.origin = service.call('getVMTimelineMicros')['timestamp']
            self.event_start = len(service.events)
        self._cpu_cursor = self.origin
        self._cpu_profiles = []

    def _call(self, method, **args):
        try:
            return self.service.call(method, **args)
        except RpcError as error:
            self.errors.append(str(error))
            return None

    def _source_line(self, isolate, location):
        script = (location.get('script') or {}).get('id')
        token = location.get('tokenPos')
        if not script or token is None:
            return None
        key = (isolate, script)
        if key not in self.scripts:
            result = self._call('getObject', isolateId=isolate, objectId=script) or {}
            self.scripts[key] = {position: row[0] for row in result.get('tokenPosTable', [])
                                 for position in row[1::2]}
        return self.scripts[key].get(token)

    def capture_cpu(self, end=None, entries=None):
        if end is None:
            end = self.service.call('getVMTimelineMicros')['timestamp']
        if end <= self._cpu_cursor:
            return
        if entries is None:
            entries = self.service.call('getVM').get('isolates', [])
        for entry in entries:
            isolate = entry['id']
            profile = self._call('getCpuSamples', isolateId=isolate,
                                 timeOriginMicros=self._cpu_cursor, timeExtentMicros=end - self._cpu_cursor)
            if profile is not None:
                self._cpu_profiles.append((isolate, profile))
        self._cpu_cursor = end

    def finish(self, reset=True, measured=None):
        end = self.service.call('getVMTimelineMicros')['timestamp']
        measured = measured or {}
        origin = max(self.origin, measured.get('measurement_vm_start_us', self.origin))
        end = max(origin, min(end, measured.get('measurement_vm_end_us', end)))
        entries = self.service.call('getVM').get('isolates', [])
        self.capture_cpu(end, entries)
        active, heap = [], {}
        for entry in entries:
            isolate = entry['id']
            detail = self._call('getIsolate', isolateId=isolate) or entry
            active.append({'name': detail.get('name'), 'id': isolate,
                           'system': detail.get('isSystemIsolate', False)})
            group = entry.get('isolateGroupId', isolate)
            if group not in heap and (not reset or group in self.allocation_baselines or group not in self.initial_groups):
                profile = self._call('getAllocationProfile', isolateId=isolate)
                if profile is not None:
                    heap[group] = profile
        cpu = [(isolate, dict(profile, samples=[
            sample for sample in profile.get('samples', []) if origin <= sample.get('timestamp', origin) < end
        ])) for isolate, profile in self._cpu_profiles]
        count, functions = top_functions(cpu, self._source_line)
        memory = allocations(heap.values(), [self.allocation_baselines.get(group, {}) for group in heap])
        result = {'vm_available': True, 'cpu_samples': count, 'functions': functions, **memory,
                  'alloc_scope': 'window_surviving_isolate_groups' if reset else 'since_last_vm_allocator_reset',
                  'active_isolate_count': len(active), 'active_isolates': active, 'vm_errors': self.errors}
        if reset:
            events = self.service.events[self.event_start:]
            if 'measurement_start_epoch_s' in measured:
                first = int(measured['measurement_start_epoch_s'] * 1000)
                last = first + measured['wall_ms']
                events = [item for item in events
                          if first <= item['event'].get('timestamp', first) < last]
            if 'GC' in self.streams:
                result.update(gc_metrics(events))
                if result['gc_ms'] is None and self.timeline_has_gc:
                    timeline = self._call('getVMTimeline', timeOriginMicros=origin,
                                          timeExtentMicros=end - origin) or {}
                    result['gc_ms'] = gc_timeline_pause(timeline.get('traceEvents', []))
                    if result['gc_ms'] is not None:
                        result['gc_time_source'] = 'vm_gc_timeline'
                elif result['gc_ms'] is not None:
                    result['gc_time_source'] = 'vm_gc_events'
            if 'Isolate' in self.streams:
                result.update(isolate_changes(events, self.initial))
        return result
