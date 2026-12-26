"""Deterministic wire corpus. A tuple of legs shares stores across reconnects."""

from dataclasses import dataclass
import json
import struct


@dataclass(frozen=True)
class Case:
    name: str
    legs: tuple = ((),)
    query: str = ""
    mode: str = "push"
    action: str = ""
    custody: bool = False


def frame(op, data=b""):
    if isinstance(data, dict):
        data = json.dumps(data).encode()
    return struct.pack("<I", op) + data


def control(phase="prepare", request="probe"):
    return frame(104, dict(conversation_id="r", record_close_only=True, request_id=request, phase=phase, watermark=0))


def audio(start=1, n=160):
    return frame(101, struct.pack("<d", start) + b"\x01\x00" * n)


def push_cases():
    for key, values in {
        "sample_rate": [
            "7999",
            "8000",
            "16000",
            "48000",
            "48001",
            "0",
            "-1",
            "",
            "bad",
            "8000.0",
            "8_000",
            "8__000",
            "8000.1",
            "8000e0",
            "99999999999999999999",
            "bad&sample_rate=8000",
        ],
        "audio_timeline": ["1", "2", "2.00", "3", "-1", "true", "2&audio_custody=0"],
        "audio_custody": ["0", "1", "1.0", "2", "99999999999999999999"],
        "record_close_protocol": ["3", "3.0", "0", "bad"],
    }.items():
        for value in values:
            yield Case(f"{key}-{value}", query=f"&{key}={value}")
    yield Case("missing-uid", action="missing")
    yield Case("empty")
    heartbeat = frame(100)
    for n in (4300, 4301):
        yield Case(f"digits-{n}", ((heartbeat,),), "&sample_rate=" + "8" * n)
    yield Case("digits-negative", ((heartbeat,),), "&sample_rate=-" + "8" * 4300)
    yield Case("digits-zero", ((heartbeat,),), "&sample_rate=" + "0" * 4301 + "8000")
    conversation = frame(103, b"r")
    transcript = frame(102, {"segments": [{"text": "hello"}], "memory_id": "r"})
    speaker = frame(105, dict(person_id="p", conversation_id="r", segment_ids=["x"]))
    external = frame(104, dict(conversation_id="r", finalization_route="external"))
    valid = [heartbeat, audio(), transcript, conversation, external, speaker]
    for op, packet in enumerate(valid, 100):
        yield Case(f"valid-{op}", ((packet,),))
        yield Case(f"repeat-{op}", ((packet, packet),))
        yield Case(f"short-header-{op}", ((packet[:3],),))
        if op != 100:
            short = packet[:11] if op == 101 else packet[:-1]
            yield Case(f"short-body-{op}", ((short,),))
    for op in [99, 106, 201, 202, 203, 204, 205, 206]:
        yield Case(f"wrong-direction-{op}", ((frame(op),),))
    for phase in ["prepare", "commit", "abort", "bad"]:
        yield Case("phase-" + phase, ((control(phase),),))
    for n in [0, 1, 64, 65]:
        yield Case(f"request-{n}", ((control(request="é" * n),),))
    for n in [0, 1, 256, 257]:
        yield Case(f"segments-{n}", ((frame(102, {"segments": [{}] * n}),),))
    yield Case("segments-large", ((frame(102, {"segments": [{"text": "a" * (4 << 20)}]}),),))
    for n in [(4 << 20) - 1, 4 << 20, (4 << 20) + 1, 16 << 20, (16 << 20) + 1]:
        yield Case(f"large-{n}", ((frame(100, bytes(n - 4)),),))
    for name, value in [("array", []), ("object", {}), ("null", None), ("number", 1)]:
        yield Case("bad-phase-" + name, ((control(value),),))
    for op, payload in [(102, b'{"segments":[]}'), (104, b"{}"), (105, b"{}")]:
        for name, prefix in [("blank", b" \t\n"), ("nbsp", b"\xc2\xa0"), ("vertical", b"\x0b")]:
            yield Case(f"space-{op}-{name}", ((frame(op, prefix + payload),),))
    for op in [102, 103, 104, 105]:
        yield Case(f"utf8-{op}", ((frame(op, b"\xc3"),),))
    for value in [-1, 0, 1, 2**63 - 1, 2**63, 1.5, True, None]:
        payload = dict(conversation_id="r", record_close_only=True, request_id="probe", phase="commit", watermark=value)
        yield Case(f"watermark-{value}", ((frame(104, payload),),))
    yield Case("legacy", ((frame(104, {"conversation_id": "r"}),),))
    yield Case(
        "missing-job", ((frame(104, {"conversation_id": "r", "finalization_job_id": "r", "dispatch_generation": 1}),),)
    )
    yield Case("text", (("hello",),))
    yield Case("empty-frame", ((b"",),))
    yield Case("mixed", (tuple(valid),))
    yield Case("reverse", (tuple(reversed(valid)),))
    yield Case("overlap", ((conversation, audio(), audio(), audio(1.005), audio(2)),), "&audio_timeline=2")
    yield Case(
        "drop-reconnect",
        ((conversation, audio()), (conversation, audio(), transcript)),
        "&audio_timeline=2",
        action="drop",
    )
    yield Case("rebind", ((conversation, audio(), frame(103, b"s"), transcript, audio()),))
    yield Case("owner-deletion", ((heartbeat,), (heartbeat,)), action="delete")
    yield Case("cloud-close", ((conversation, external),), custody=True)
    yield Case("cloud-window", ((conversation, audio(), external),), "&audio_timeline=2&audio_custody=1", custody=True)
    yield Case("rolling", ((conversation, heartbeat),), action="restart")
    yield Case("draining", query="&audio_timeline=2", action="drain")


def listen_cases():
    pcm = b"\x80" * 480
    controls = tuple(
        json.dumps(dict(type=kind))
        for kind in [
            "start_onboarding",
            "skip_question",
            "suggested_transcript",
            "local_preview_engine_unavailable",
            "speaker_assigned",
            "background_socket_health",
        ]
    )
    chunk = dict(type="image_chunk", id="photo", data="YQ==", index=1, total=4096)
    part = json.dumps(chunk)
    checkpoint = json.dumps(dict(type="end_checkpoint", version=1, end_id="b61e825b-e414-4660-97ac-7640cee54c10"))
    for mode in ["proxy", "edge"]:
        for key, value in [("sample_rate", "0"), ("channels", "bad"), ("codec", "wrong"), ("sample_rate", "8000.0")]:
            yield Case(f"{mode}-{key}-{value}", query=f"&{key}={value}", mode=mode)
        silence = bytes.fromhex("f8fffe")
        for codec, packets in [
            ("pcm16", (bytes(640), bytes(640))),
            ("opus", (silence, silence)),
            ("opus_fs320", (silence, silence)),
            ("pcm8", (pcm, pcm)),
        ]:
            query = f"&codec={codec}&sample_rate=16000"
            yield Case(f"{mode}-16k-{codec}", (packets,), query, mode)
        yield Case(f"{mode}-16k-odd", ((b"a", bytes(640)),), "&codec=pcm16&sample_rate=16000", mode)
        yield Case(f"{mode}-16k-short", ((silence[:1], silence),), "&codec=opus&sample_rate=16000", mode)
        for key, packets in [
            ("audio", (pcm, pcm, pcm)),
            ("controls", (pcm, *controls, pcm)),
            ("checkpoint", (pcm, checkpoint, checkpoint)),
            ("image", (part, part, pcm)),
            ("image-over", (json.dumps(dict(chunk, total=4097)),)),
            ("image-change", (part, json.dumps(dict(chunk, total=2)))),
            ("claim-large", (json.dumps(dict(type="capture_evidence_frame", pad="x" * 65536)), pcm)),
            ("tiny", (b"", b"\x80", pcm)),
            ("text", ("ping", "{", "[]", '{"type":"listen_idle_v1"}', pcm)),
            ("barrier", (pcm, '{"type":"client_state","state":"foreground"}', pcm)),
            ("claim", ('{"type":"capture_evidence_frame"}', '{"type":"capture_evidence_frame"}', pcm)),
            ("end", (pcm, '{"type":"finalization_reason","reason":"user_stop"}')),
            ("limit", (bytes(65535),)),
            ("over", (bytes(65536),)),
            ("transport", ("x" * ((16 << 20) + 1),)),
        ]:
            yield Case(f"{mode}-{key}", (packets,), mode=mode)
        yield Case(mode + "-drop", ((pcm,), (pcm,)), mode=mode, action="drop")
        yield Case(mode + "-delete", ((), ()), mode=mode, action="delete")
    yield Case("edge-drain", ((pcm,),), mode="edge", action="drain")
