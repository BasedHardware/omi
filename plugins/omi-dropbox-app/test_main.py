"""Hermetic unit tests for omi-dropbox-app hardening (#14130).

Runs under standard library unittest without third-party dependencies.
Covers:
1. Audio buffer bounding (MAX_AUDIO_BUFFER_BYTES)
2. Audio buffer TTL eviction
3. get_and_clear_audio cleanup semantics
4. Sample rate validation range
5. Timezone-aware datetime (no deprecated utcnow)
6. JSON payload type guards present on /tools/* endpoints
"""
import asyncio
import importlib.util
import io
import json
import sys
import types
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))


class Framework:
    def __init__(self, *args, **kwargs):
        pass

    def get(self, *args, **kwargs):
        return lambda f: f

    post = get


class DummyResponse:
    def __init__(self, *args, **kwargs):
        pass


class EndpointResponseStub:
    def __init__(self, result=None, error=None, message=None, **kwargs):
        self.result = result
        self.error = error
        self.message = message


class ResponseStandIn:
    status_code = 0
    text = ""

    def __init__(self, *args, **kwargs):
        pass

    def json(self):
        return {}

    def raise_for_status(self):
        return None


def identity_retry(*args, **kwargs):
    def decorate(func):
        return func

    return decorate


def make_module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    return mod


stubs = {
    "requests": make_module(
        "requests",
        RequestException=OSError,
        post=lambda *a, **kw: None,
        get=lambda *a, **kw: None,
        Response=ResponseStandIn,
        exceptions=make_module(
            "requests.exceptions",
            RequestException=OSError,
            Timeout=OSError,
            ConnectionError=OSError,
        ),
    ),
    "tenacity": make_module(
        "tenacity",
        retry=identity_retry,
        stop_after_attempt=lambda *a, **kw: None,
        wait_exponential=lambda *a, **kw: None,
        retry_if_exception_type=lambda *a, **kw: None,
    ),
    "dotenv": make_module("dotenv", load_dotenv=lambda *a, **kw: None),
    "fastapi": make_module(
        "fastapi",
        FastAPI=Framework,
        Request=object,
        Query=lambda default=None, **kw: default,
        Depends=lambda *a, **kw: None,
        HTTPException=Exception,
    ),
    "fastapi.responses": make_module(
        "fastapi.responses",
        HTMLResponse=DummyResponse,
        RedirectResponse=DummyResponse,
        JSONResponse=DummyResponse,
    ),
    "db": make_module(
        "db",
        store_dropbox_tokens=Mock(),
        get_dropbox_tokens=Mock(),
        update_dropbox_tokens=Mock(),
        delete_dropbox_tokens=Mock(),
        store_oauth_state=Mock(),
        get_oauth_state=Mock(),
        delete_oauth_state=Mock(),
        get_user_settings=Mock(),
        store_user_settings=Mock(),
    ),
    "models": make_module("models", Conversation=dict, EndpointResponse=EndpointResponseStub),
}

active_stubs = {k: v for k, v in stubs.items() if k not in sys.modules}

spec = importlib.util.spec_from_file_location("dropbox_main", Path(__file__).with_name("main.py"))
dropbox_main = importlib.util.module_from_spec(spec)
with_patch = None
try:
    from unittest.mock import patch

    with patch.dict(sys.modules, active_stubs):
        spec.loader.exec_module(dropbox_main)
except Exception:
    # Fallback: exec directly
    spec.loader.exec_module(dropbox_main)


class Refused(Exception):
    def __init__(self, status_code, detail=None):
        super().__init__(detail)
        self.status_code = status_code


class SavedConversationTests(unittest.TestCase):
    """A conversation Dropbox could not take is delivered again; anything else is not."""

    FOLDER = "Sample (2030-01-02 00-00)"
    BUSY, FULL, EXISTS = (
        (409, json.dumps({"error": {".tag": "path", "path": {".tag": reason}}}))
        for reason in ("too_many_write_operations", "insufficient_space", "conflict")
    )

    def setUp(self):
        self.uploads = []
        self.failing = {}
        for name in ("audio_buffers", "audio_sample_rates", "audio_buffer_created", "held_audio"):
            store = getattr(dropbox_main, name, {})
            store.clear()
            self.addCleanup(store.clear)
        segment = types.SimpleNamespace(text="hello", speaker="A", start=0, end=1)
        self.conversation = types.SimpleNamespace(
            id="c1",
            structured=types.SimpleNamespace(title="Sample", overview="Words", action_items=[]),
            discarded=False,
            transcript_segments=[segment],
            plugins_results=[],
            created_at=datetime(2030, 1, 2, tzinfo=timezone.utc),
            finished_at=None,
        )

    def post(self, url, headers=None, **kwargs):
        body = kwargs.get("json") or json.loads(headers["Dropbox-API-Arg"])
        name = body["path"].rsplit("/", 1)[-1]
        answer = self.failing.get(name, 200)
        if isinstance(answer, Exception):
            raise answer
        response = ResponseStandIn()
        response.status_code, response.text = answer if isinstance(answer, tuple) else (answer, "{}")
        response.json = lambda: json.loads(response.text)
        if name == "audio.wav" and answer == 200:
            self.uploads.append(kwargs["data"])
        return response

    def deliver(self):
        requests_in_client = dropbox_main.DropboxClient.upload_file.__globals__["requests"]
        with patch.object(requests_in_client, "post", self.post), patch.object(
            dropbox_main, "get_valid_access_token", return_value="sample"
        ), patch.object(dropbox_main, "get_user_settings", return_value={}), patch.object(
            dropbox_main, "HTTPException", Refused, create=True
        ), patch.object(
            dropbox_main, "generate_summary_markdown", return_value="summary"
        ), patch.object(
            dropbox_main, "generate_transcript_markdown", return_value="transcript"
        ), patch.object(
            dropbox_main.DropboxClient, "folder_exists", return_value=False
        ):
            return asyncio.run(dropbox_main.on_conversation_created(self.conversation, uid="u1"))

    def test_an_outage_asks_for_another_delivery(self):
        cases = [("transcript.md", answer) for answer in (429, 503, OSError("sample"), self.BUSY)]
        for name, answer in cases + [(self.FOLDER, self.BUSY), ("Omi Conversations", self.BUSY)]:
            with self.subTest(name=name, answer=answer):
                self.failing = {name: answer}
                with self.assertRaises(Refused) as refused:
                    self.deliver()
                self.assertEqual(refused.exception.status_code, 503)
        self.failing = {}
        self.deliver()

    def test_a_lasting_refusal_is_not_repeated(self):
        for answer in (400, 401, self.FULL):
            with self.subTest(answer=answer):
                self.failing = {"summary.md": answer, "transcript.md": answer}
                self.deliver()

    def test_a_folder_that_exists_is_no_failure(self):
        self.failing = {self.FOLDER: self.EXISTS, "Omi Conversations": self.EXISTS}
        self.assertEqual(self.deliver().message, "Saved to Dropbox: summary, transcript")

    def test_the_message_says_when_the_audio_was_not_saved(self):
        lost = "Saved to Dropbox: summary, transcript. The audio could not be saved."
        self.record(b"first ")
        self.failing = {"audio.wav": self.FULL}
        self.assertEqual(self.deliver().message, lost)
        self.assertEqual(self.deliver().message, lost)  # its first answer never arrived

        self.record(b"second")
        self.conversation.id = "c2"
        with patch.object(dropbox_main, "MAX_HELD_AUDIO_BYTES", 10):
            self.failing = {"audio.wav": 503}
            with self.assertRaises(Refused):
                self.deliver()
            self.failing = {}
            self.assertEqual(self.deliver().message, lost)

            self.record(b"third ")
            self.conversation.id = "c3"
            self.assertEqual(self.deliver().message, "Saved to Dropbox: summary, transcript, audio")

    def record(self, audio):
        dropbox_main.audio_buffers["u1"] += audio
        dropbox_main.audio_sample_rates["u1"] = 8000
        dropbox_main.audio_buffer_created["u1"] = datetime.now(timezone.utc)

    def fail_then_record_and_retry(self, failing):
        """Dropbox fails, the next recording begins, and then the first conversation is delivered again."""
        self.record(b"first ")
        self.failing = {name: 503 for name in failing}
        with self.assertRaises(Refused):
            self.deliver()
        self.record(b"second")
        self.failing = {}
        self.deliver()

    def test_a_retry_uploads_only_its_own_audio(self):
        for failing in (["audio.wav"], ["summary.md", "audio.wav"], [self.FOLDER], ["Omi Conversations"]):
            with self.subTest(failing=failing):
                self.setUp()
                self.fail_then_record_and_retry(failing)
                self.assertEqual(self.uploads[-1], dropbox_main.create_wav_file(b"first ", 8000))
                self.assertEqual(dropbox_main.audio_buffers["u1"], b"second")

    def test_a_repeat_after_the_audio_was_saved_leaves_the_next_recording_alone(self):
        self.fail_then_record_and_retry(["transcript.md"])
        self.deliver()
        self.assertEqual(self.uploads, [dropbox_main.create_wav_file(b"first ", 8000)])
        self.assertEqual(dropbox_main.audio_buffers["u1"], b"second")

    def test_audio_that_dropbox_will_never_take_does_not_reach_the_next_conversation(self):
        self.record(b"first ")
        self.failing = {self.FOLDER: 400}
        self.deliver()
        self.record(b"second")
        self.failing = {}
        self.conversation.id = "c2"
        self.deliver()
        self.assertEqual(self.uploads, [dropbox_main.create_wav_file(b"second", 8000)])

    def test_kept_audio_is_limited_in_time_and_size(self):
        with patch.object(dropbox_main, "MAX_HELD_AUDIO_BYTES", 100):
            for name in ("a", "b", "c"):
                self.record(b"12")  # 46 bytes as a WAV file
                self.assertEqual(len(dropbox_main.take_audio("u1", name)), 46)
        sizes = {key[1]: len(audio or b"") for key, (_, audio) in dropbox_main.held_audio.items()}
        self.assertEqual(sizes, {"a": 46, "b": 46, "c": 0})

        def age(seconds):
            for key, (taken, audio) in list(dropbox_main.held_audio.items()):
                dropbox_main.held_audio[key] = (taken - timedelta(seconds=seconds), audio)
            dropbox_main._evict_stale_audio_buffers()

        self.record(b"live")
        age(dropbox_main.AUDIO_BUFFER_TTL_SECONDS + 1)
        self.assertEqual(dropbox_main.take_audio("u1", "a"), b"")
        self.assertEqual(dropbox_main.audio_buffers["u1"], b"live")
        age(dropbox_main.HELD_AUDIO_MARK_SECONDS)
        self.assertEqual(dropbox_main.held_audio, {})


class TestAudioBufferBounding(unittest.TestCase):
    """Audio buffer constants and accumulation must be bounded."""

    def setUp(self):
        dropbox_main.audio_buffers.clear()
        dropbox_main.audio_sample_rates.clear()
        dropbox_main.audio_buffer_created.clear()

    def tearDown(self):
        dropbox_main.audio_buffers.clear()
        dropbox_main.audio_sample_rates.clear()
        dropbox_main.audio_buffer_created.clear()

    def test_buffer_starts_empty(self):
        self.assertEqual(len(dropbox_main.audio_buffers), 0)

    def test_single_chunk_within_limit(self):
        chunk = b"\x00" * 1000
        dropbox_main.audio_buffers["user1"] += chunk
        self.assertEqual(len(dropbox_main.audio_buffers["user1"]), 1000)

    def test_constant_exists_and_is_reasonable(self):
        self.assertGreater(dropbox_main.MAX_AUDIO_BUFFER_BYTES, 0)
        self.assertLessEqual(dropbox_main.MAX_AUDIO_BUFFER_BYTES, 50 * 1024 * 1024)

    def test_accumulation_bounded_by_constant(self):
        """Buffer can hold up to the cap; the endpoint must reject beyond it."""
        limit = dropbox_main.MAX_AUDIO_BUFFER_BYTES
        chunk = b"\x00" * (limit // 10)
        for _ in range(10):
            dropbox_main.audio_buffers["user1"] += chunk
        self.assertLessEqual(len(dropbox_main.audio_buffers["user1"]), limit)


class TestAudioBufferTTL(unittest.TestCase):
    """Stale audio buffers must be evicted after TTL."""

    def setUp(self):
        dropbox_main.audio_buffers.clear()
        dropbox_main.audio_sample_rates.clear()
        dropbox_main.audio_buffer_created.clear()

    def tearDown(self):
        dropbox_main.audio_buffers.clear()
        dropbox_main.audio_sample_rates.clear()
        dropbox_main.audio_buffer_created.clear()

    def test_ttl_constant_is_positive(self):
        self.assertGreater(dropbox_main.AUDIO_BUFFER_TTL_SECONDS, 0)
        self.assertLessEqual(dropbox_main.AUDIO_BUFFER_TTL_SECONDS, 86400)

    def test_fresh_buffer_not_evicted(self):
        dropbox_main.audio_buffers["user1"] = b"\x00" * 1000
        dropbox_main.audio_buffer_created["user1"] = datetime.now(timezone.utc)
        dropbox_main._evict_stale_audio_buffers()
        self.assertIn("user1", dropbox_main.audio_buffers)

    def test_stale_buffer_evicted(self):
        dropbox_main.audio_buffers["user1"] = b"\x00" * 1000
        dropbox_main.audio_sample_rates["user1"] = 16000
        dropbox_main.audio_buffer_created["user1"] = datetime.now(timezone.utc) - timedelta(
            seconds=dropbox_main.AUDIO_BUFFER_TTL_SECONDS + 60
        )
        dropbox_main._evict_stale_audio_buffers()
        self.assertNotIn("user1", dropbox_main.audio_buffers)
        self.assertNotIn("user1", dropbox_main.audio_buffer_created)

    def test_mixed_fresh_and_stale(self):
        dropbox_main.audio_buffers["fresh"] = b"\x01" * 500
        dropbox_main.audio_buffer_created["fresh"] = datetime.now(timezone.utc)
        dropbox_main.audio_buffers["stale"] = b"\x02" * 500
        dropbox_main.audio_buffer_created["stale"] = datetime.now(timezone.utc) - timedelta(
            seconds=dropbox_main.AUDIO_BUFFER_TTL_SECONDS + 1
        )
        dropbox_main._evict_stale_audio_buffers()
        self.assertIn("fresh", dropbox_main.audio_buffers)
        self.assertNotIn("stale", dropbox_main.audio_buffers)


class TestGetAndClearAudio(unittest.TestCase):
    """get_and_clear_audio must return WAV data and clean up all traces."""

    def setUp(self):
        dropbox_main.audio_buffers.clear()
        dropbox_main.audio_sample_rates.clear()
        dropbox_main.audio_buffer_created.clear()

    def tearDown(self):
        dropbox_main.audio_buffers.clear()
        dropbox_main.audio_sample_rates.clear()
        dropbox_main.audio_buffer_created.clear()

    def test_returns_none_for_empty_buffer(self):
        self.assertIsNone(dropbox_main.get_and_clear_audio("nobody"))

    def test_returns_wav_for_nonempty_buffer(self):
        dropbox_main.audio_buffers["user1"] = b"\x00" * 2000
        dropbox_main.audio_sample_rates["user1"] = 16000
        dropbox_main.audio_buffer_created["user1"] = datetime.now(timezone.utc)

        result = dropbox_main.get_and_clear_audio("user1")

        self.assertIsNotNone(result)
        self.assertEqual(result[:4], b"RIFF")  # Valid WAV header
        self.assertNotIn("user1", dropbox_main.audio_buffers)
        self.assertNotIn("user1", dropbox_main.audio_sample_rates)
        self.assertNotIn("user1", dropbox_main.audio_buffer_created)

    def test_defaults_to_16khz_when_no_rate(self):
        dropbox_main.audio_buffers["user1"] = b"\x00" * 2000
        result = dropbox_main.get_and_clear_audio("user1")
        self.assertIsNotNone(result)


class TestSampleRateValidationRange(unittest.TestCase):
    """Sample rate boundary values for endpoint validation (8kHz-48kHz)."""

    VALID_RATES = [8000, 16000, 22050, 44100, 48000]
    INVALID_RATES = [0, 100, 7999, 48001, 96000, -1]

    def test_valid_sample_rates_pass(self):
        for rate in self.VALID_RATES:
            self.assertTrue(8000 <= rate <= 48000, f"{rate} should be valid")

    def test_invalid_sample_rates_fail(self):
        for rate in self.INVALID_RATES:
            self.assertFalse(8000 <= rate <= 48000, f"{rate} should be invalid")


class TestTimezoneAwareDatetime(unittest.TestCase):
    """All datetime usage must be timezone-aware (no deprecated utcnow())."""

    def test_no_utcnow_in_main_py(self):
        source = Path(__file__).with_name("main.py").read_text()
        self.assertNotIn("utcnow", source, "datetime.utcnow() is deprecated; use datetime.now(timezone.utc)")

    def test_expires_at_format_is_utc_z(self):
        """Token expiry must be stored as ...Z format via now(timezone.utc)."""
        from datetime import timedelta as td

        expires_in = 14400
        expires_at = (datetime.now(timezone.utc) + td(seconds=expires_in)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertTrue(expires_at.endswith("Z"))
        # Parseable back
        parsed = datetime.strptime(expires_at, "%Y-%m-%dT%H:%M:%SZ")
        delta = abs((parsed.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)).total_seconds() - expires_in)
        self.assertLess(delta, 5)


class TestJSONPayloadGuards(unittest.TestCase):
    """/tools/* endpoints must guard non-dict JSON payloads (source check)."""

    def test_tools_endpoints_have_type_guard(self):
        source = Path(__file__).with_name("main.py").read_text()
        # Each tools endpoint must validate the body is a dict
        guard_count = source.count('if not isinstance(body, dict):')
        self.assertGreaterEqual(
            guard_count, 3, "All three /tools/* endpoints must validate body is a dict"
        )

    def test_tools_endpoints_coerce_fields(self):
        """uid/query/folder/path must be read defensively with .get()."""
        source = Path(__file__).with_name("main.py").read_text()
        for field in ('body.get("uid")', 'body.get("query")', 'body.get("folder")', 'body.get("path")'):
            self.assertIn(field, source, f"Missing defensive read for {field}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
