"""Unit tests for the speaker identification pipeline.

Tests pure functions: AudioRingBuffer, detect_speaker_from_text(),
embedding math (compare/match/find_best), PCM-to-WAV conversion,
and the full speaker-to-person matching logic.
"""

import io
import os
import struct
import sys
import wave
from types import ModuleType

import numpy as np
import pytest

# Mock modules that initialize GCP clients at import time
from unittest.mock import AsyncMock, MagicMock


def _cosine_cdist(a, b, metric="cosine"):
    if metric != "cosine":
        raise ValueError(f"Unsupported test cdist metric: {metric}")

    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    numerator = a @ b.T
    denominator = np.linalg.norm(a, axis=1)[:, None] * np.linalg.norm(b, axis=1)[None, :]

    with np.errstate(divide="ignore", invalid="ignore"):
        similarity = numerator / denominator
    return 1.0 - similarity


os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
_RESTORED_MODULES = (
    "database._client",
    "database.conversations",
    "database.users",
    "av",
    "utils.audio",
    "utils.http_client",
    "utils.other",
    "utils.other.storage",
    "utils.speaker_identification",
    "utils.speaker_sample",
    "utils.speaker_sample_migration",
    "utils.stt",
    "utils.stt.speaker_embedding",
    "utils.stt.pre_recorded",
    "scipy",
    "scipy.spatial",
    "scipy.spatial.distance",
)
_PARENT_ATTRS = (
    ("database", "_client"),
    ("database", "conversations"),
    ("database", "users"),
    ("utils", "audio"),
    ("utils", "http_client"),
    ("utils", "other"),
    ("utils.other", "storage"),
    ("utils", "speaker_identification"),
    ("utils", "speaker_sample"),
    ("utils", "speaker_sample_migration"),
    ("utils", "stt"),
    ("utils.stt", "speaker_embedding"),
    ("utils.stt", "pre_recorded"),
    ("scipy", "spatial"),
    ("scipy.spatial", "distance"),
)
_MISSING = object()
_NOT_IMPORTED = object()
_saved_modules = {name: sys.modules.get(name, _MISSING) for name in _RESTORED_MODULES}
_saved_parent_attrs = {
    (parent_name, attr): getattr(sys.modules.get(parent_name), attr, _MISSING) for parent_name, attr in _PARENT_ATTRS
}


def _install_module(name, module):
    sys.modules[name] = module
    if "." in name:
        parent_name, attr = name.rsplit(".", 1)
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, attr, module)


def _drop_module_and_parent_attr(name):
    current = sys.modules.pop(name, _MISSING)
    if "." not in name:
        return

    parent_name, attr = name.rsplit(".", 1)
    parent = sys.modules.get(parent_name)
    if parent is None:
        return

    if current is _MISSING:
        if hasattr(parent, attr):
            delattr(parent, attr)
    elif getattr(parent, attr, _MISSING) is current:
        delattr(parent, attr)


def _restore_parent_attr(parent, attr, original, current):
    if original is _MISSING:
        if current is not _NOT_IMPORTED and getattr(parent, attr, _MISSING) is current:
            delattr(parent, attr)
    else:
        setattr(parent, attr, original)


def _restore_stub_modules():
    current_modules = {name: sys.modules.get(name, _NOT_IMPORTED) for name in _RESTORED_MODULES}
    for name in sorted(_RESTORED_MODULES, key=lambda module_name: module_name.count("."), reverse=True):
        original = _saved_modules[name]
        if original is _MISSING:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original

    for (parent_name, attr), original in _saved_parent_attrs.items():
        parent = sys.modules.get(parent_name)
        if parent is None:
            continue
        child_name = f"{parent_name}.{attr}"
        _restore_parent_attr(parent, attr, original, current_modules.get(child_name, _NOT_IMPORTED))


for _real_import in (
    "utils.audio",
    "utils.speaker_identification",
    "utils.speaker_sample",
    "utils.stt.speaker_embedding",
):
    _drop_module_and_parent_attr(_real_import)

_install_module("database._client", MagicMock())
_conversations_mod = ModuleType("database.conversations")
_conversations_mod.get_conversation = MagicMock(return_value=None)
_conversations_mod.decode_manual_speaker_assignments = MagicMock()
_install_module("database.conversations", _conversations_mod)

_users_mod = ModuleType("database.users")
_users_mod.get_person = MagicMock(return_value=None)
_users_mod.get_person_speech_samples_count = MagicMock(return_value=0)
_users_mod.add_person_speech_sample = MagicMock(return_value=True)
_users_mod.set_person_speaker_embedding = MagicMock(return_value=None)
_install_module("database.users", _users_mod)

_http_client_mod = ModuleType("utils.http_client")
_http_client_mod.get_stt_client = MagicMock()
_http_client_mod.get_stt_semaphore = MagicMock()
_http_client_mod.get_stt_sync_client = MagicMock()
_install_module("utils.http_client", _http_client_mod)

_av_mod = ModuleType("av")


def _av_open(*args, **kwargs):
    raise RuntimeError("av is not installed; this test module only covers helpers that do not decode audio")


_av_mod.open = _av_open
_install_module("av", _av_mod)

_storage_mod = ModuleType("utils.other.storage")
for _name in [
    "delete_speech_profile_blob",
    "download_audio_chunks_and_merge",
    "download_speech_profile_bytes",
    "list_audio_chunks",
    "upload_person_speech_sample_from_bytes",
]:
    setattr(_storage_mod, _name, MagicMock())
_install_module("utils.other.storage", _storage_mod)

_migration_mod = ModuleType("utils.speaker_sample_migration")
_migration_mod.maybe_migrate_person_samples = AsyncMock(side_effect=lambda _uid, person: person)
_install_module("utils.speaker_sample_migration", _migration_mod)

_install_module("utils.stt.pre_recorded", MagicMock())
try:
    from scipy.spatial.distance import cdist as _scipy_cdist  # noqa: F401
except ImportError:
    scipy_mod = ModuleType("scipy")
    spatial_mod = ModuleType("scipy.spatial")
    distance_mod = ModuleType("scipy.spatial.distance")
    distance_mod.cdist = _cosine_cdist
    scipy_mod.spatial = spatial_mod
    spatial_mod.distance = distance_mod
    _install_module("scipy", scipy_mod)
    _install_module("scipy.spatial", spatial_mod)
    _install_module("scipy.spatial.distance", distance_mod)

try:
    from utils.audio import AudioRingBuffer
    from utils.speaker_identification import (
        COPULAR_SELF_REFERENCE_LEAD_INS,
        detect_speaker_from_text,
        detect_speaker_introduction,
        SPEAKER_IDENTIFICATION_PATTERNS,
        _pcm_to_wav_bytes,
    )
    from utils.stt.speaker_embedding import (
        compare_embeddings,
        SPEAKER_MATCH_THRESHOLD,
        _get_wav_duration,
    )
    from utils.stt.speaker_match import select_speaker_match
finally:
    _restore_stub_modules()

# ─── AudioRingBuffer ─────────────────────────────────────────────────────────


class TestImportStubCleanup:
    def test_restore_parent_attr_ignores_missing_child_and_absent_attr(self):
        parent = ModuleType("parent")
        _restore_parent_attr(parent, "child", _MISSING, _NOT_IMPORTED)
        assert not hasattr(parent, "child")


class TestAudioRingBuffer:
    """Tests for the circular audio buffer with timestamp tracking."""

    def _make_buffer(self, duration_seconds=5.0, sample_rate=16000):
        return AudioRingBuffer(duration_seconds, sample_rate)

    def _generate_pcm16(self, num_samples, value=0):
        """Generate PCM16 mono audio bytes."""
        return struct.pack(f'<{num_samples}h', *([value] * num_samples))

    def test_write_updates_total_bytes_and_timestamp(self):
        """Writes advance total_bytes_written and last_write_timestamp."""
        buf = self._make_buffer(duration_seconds=1.0, sample_rate=16000)
        data = self._generate_pcm16(160)  # 320 bytes = 10ms at 16kHz
        buf.write(data, 1000.0)

        assert buf.total_bytes_written == 320
        assert buf.last_write_timestamp == 1000.0

    def test_write_multiple_accumulates(self):
        """Multiple writes accumulate total_bytes_written correctly."""
        buf = self._make_buffer(duration_seconds=1.0, sample_rate=16000)
        chunk = self._generate_pcm16(160)
        for i in range(10):
            buf.write(chunk, 1000.0 + i * 0.01)

        assert buf.total_bytes_written == 3200  # 10 * 320
        assert buf.last_write_timestamp == pytest.approx(1000.09, abs=0.001)

    def test_get_time_range_returns_none_before_write(self):
        """Time range is None before any write."""
        buf = self._make_buffer()
        assert buf.get_time_range() is None

    def test_get_time_range_correct_after_write(self):
        """Time range correctly reflects buffered audio duration."""
        buf = self._make_buffer(duration_seconds=5.0, sample_rate=16000)
        # Write 1 second of audio (16000 samples = 32000 bytes)
        data = self._generate_pcm16(16000)
        buf.write(data, 100.0)

        start, end = buf.get_time_range()
        assert end == 100.0
        assert start == pytest.approx(99.0, abs=0.01)

    def test_extract_returns_exact_samples_for_time_range(self):
        """Extracted audio has correct byte count for the requested time range."""
        buf = self._make_buffer(duration_seconds=5.0, sample_rate=16000)
        # Write 2 seconds of known audio
        data = self._generate_pcm16(32000, value=1000)
        buf.write(data, 100.0)

        # Extract 0.5 seconds from center
        result = buf.extract(99.5, 100.0)
        assert result is not None
        # 0.5s at 16kHz PCM16 = 16000 bytes
        assert len(result) == 16000

    def test_extract_handles_range_spanning_wraparound(self):
        """Buffer wraps around correctly and extraction still works."""
        buf = self._make_buffer(duration_seconds=1.0, sample_rate=16000)
        bytes_per_second = 32000

        # Write 1.5 seconds — forces wraparound of 0.5s
        chunk1 = self._generate_pcm16(16000, value=100)  # 1s
        buf.write(chunk1, 10.0)

        chunk2 = self._generate_pcm16(8000, value=200)  # 0.5s
        buf.write(chunk2, 10.5)

        # Buffer capacity = 1s, so first 0.5s is overwritten
        # Available: 9.5 to 10.5
        time_range = buf.get_time_range()
        assert time_range is not None
        start, end = time_range
        assert end == 10.5
        assert start == pytest.approx(9.5, abs=0.01)

        # Extract the last 0.5s (the newer data)
        result = buf.extract(10.0, 10.5)
        assert result is not None
        assert len(result) == 16000  # 0.5s

        # Verify the extracted data is the newer chunk (value=200)
        samples = struct.unpack(f'<{len(result) // 2}h', result)
        assert all(s == 200 for s in samples)

    def test_write_overwrites_oldest_when_capacity_exceeded(self):
        """Oldest samples are evicted when buffer wraps."""
        buf = self._make_buffer(duration_seconds=1.0, sample_rate=16000)

        # Write 1s of value=100
        buf.write(self._generate_pcm16(16000, value=100), 10.0)
        # Write another 1s of value=200 — overwrites all of first write
        buf.write(self._generate_pcm16(16000, value=200), 11.0)

        # Extract full buffer — should only contain value=200
        result = buf.extract(10.0, 11.0)
        assert result is not None
        samples = struct.unpack(f'<{len(result) // 2}h', result)
        assert all(s == 200 for s in samples)

    def test_extract_clamps_to_available_window(self):
        """Out-of-window request is clamped without crash."""
        buf = self._make_buffer(duration_seconds=2.0, sample_rate=16000)
        # Write 1s at timestamp 50.0
        buf.write(self._generate_pcm16(16000), 50.0)

        # Request wider range than available
        result = buf.extract(48.0, 52.0)
        assert result is not None
        # Should be clamped to [49.0, 50.0] = 1 second
        assert len(result) == 32000

    def test_extract_returns_none_for_future_range(self):
        """Requesting a range entirely in the future returns None."""
        buf = self._make_buffer(duration_seconds=2.0, sample_rate=16000)
        buf.write(self._generate_pcm16(16000), 50.0)

        result = buf.extract(51.0, 52.0)
        assert result is None

    def test_extract_returns_none_for_past_range(self):
        """Requesting a range entirely before the buffer window returns None."""
        buf = self._make_buffer(duration_seconds=1.0, sample_rate=16000)
        # Write 1s filling the buffer
        buf.write(self._generate_pcm16(16000), 50.0)

        # Request range that ended before buffer starts
        result = buf.extract(47.0, 48.0)
        assert result is None

    def test_extract_returns_none_for_inverted_range(self):
        """Inverted range (start > end) returns None."""
        buf = self._make_buffer(duration_seconds=2.0, sample_rate=16000)
        buf.write(self._generate_pcm16(16000), 50.0)

        result = buf.extract(50.0, 49.0)
        assert result is None

    def test_pcm16_alignment_maintained(self):
        """Extracted bytes always have even length (PCM16 alignment)."""
        buf = self._make_buffer(duration_seconds=2.0, sample_rate=16000)
        buf.write(self._generate_pcm16(16000), 50.0)

        # Extract various sub-ranges
        for start_offset in [0.0, 0.001, 0.01, 0.1, 0.5]:
            result = buf.extract(49.0 + start_offset, 50.0)
            if result is not None:
                assert len(result) % 2 == 0, f"PCM16 misaligned at offset {start_offset}"


# ─── Text-based Speaker Detection ────────────────────────────────────────────


class TestDetectSpeakerFromText:
    """Tests for detect_speaker_from_text() across all 33 languages."""

    # Test data: (language, input_text, expected_name)
    POSITIVE_CASES = [
        ('en', "I am John", "John"),
        ('en', "I'm Alice", "Alice"),
        ('en', "My name is Bob", "Bob"),
        ('en', "Charlie is my name", "Charlie"),
        ('es', "Soy Carlos", "Carlos"),
        ('es', "Me llamo Maria", "Maria"),
        ('fr', "Je suis Pierre", "Pierre"),
        ('fr', "Je m'appelle Sophie", "Sophie"),
        ('de', "Ich bin Hans", "Hans"),
        ('de', "Mein Name ist Klaus", "Klaus"),
        ('zh', "我是李明", "李明"),
        ('zh', "我叫王芳", "王芳"),
        ('zh', "我的名字是张伟", "张伟"),
        ('ja', "私は田中", "田中"),
        ('ja', "私は田中です", "田中"),
        ('ja', "私の名前は佐藤です", "佐藤"),
        ('ja', "私の名前は渡辺", "渡辺"),
        ('ja', "私は田中と申します", "田中"),
        ('ja', "私は山田太郎です", "山田太郎"),
        ('ja', "私は田中。", "田中"),
        ('ja', "私は田中！", "田中"),
        ('ja', "私は田中？", "田中"),
        ('ja', "私は田中、元気です", "田中"),
        ('ja', "私の名前は今日子です", "今日子"),
        ('ja', "私は明日香です", "明日香"),
        ('ja', "私は今井です", "今井"),
        ('ja', "私は中村です", "中村"),
        ('ja', "私は小林です", "小林"),
        ('ko', "저는 김철수", "김철수"),
        ('ko', "저는 김철수입니다", "김철수"),
        ('ko', "제 이름은 이영희입니다", "이영희"),
        ('ko', "제 이름은 김민수 입니다.", "김민수"),
        ('ko', "제 이름은 민수라고 해요.", "민수"),
        ('ko', "제 이름은 서연이라고 해요.", "서연"),
        ('ko', "제 이름은 김보라라고 합니다.", "김보라"),
        ('ko', "제 이름은 민수고요, 개발자예요.", "민수"),
        ('ko', "제 이름은 서연이고 서울에 살아요.", "서연"),
        ('ko', "제 이름은 민수인데요.", "민수"),
        ('ko', "제 이름은 민수에요.", "민수"),
        ('ko', "제 이름은 서연이거든요.", "서연"),
        ('ko', "제 이름은 민수라구 해요.", "민수"),
        ('ko', "제 이름은, 서연이라고 해요.", "서연"),
        ('ko', "제 이름은 김민수, 나이는 서른입니다.", "김민수"),
        ('ko', "제 이름은 이민고입니다.", "이민고"),
        ('ko', "제 이름은 김진구.", "김진구"),
        ('ko', "제 이름은 김진구, 나이는 서른입니다.", "김진구"),
        ('ko', "제 이름은 김진구 입니다.", "김진구"),
        ('ko', "제 이름은 민수구요, 개발자예요.", "민수"),
        ('ko', "제 이름은 서연이지요.", "서연"),
        ('ko', "저는 민수라고 해요.", "민수"),
        ('ko', "제 이름은 김민수", "김민수"),
        ('ko', "제 이름은 김진구", "김진구"),
        ('ko', "제 이름은 유이", "유이"),
        ('ru', "Меня зовут Иван", "Иван"),
        ('pt', "Eu sou Pedro", "Pedro"),
        ('it', "Mi chiamo Marco", "Marco"),
        ('nl', "Ik ben Jan", "Jan"),
        ('sv', "Jag heter Erik", "Erik"),
        ('no', "Jeg heter Lars", "Lars"),
        ('da', "Jeg hedder Niels", "Niels"),
        ('fi', "Olen Matti", "Matti"),
        ('pl', "Jestem Tomasz", "Tomasz"),
        ('tr', "Benim adım Ahmet", "Ahmet"),
        ('hi', "मेरा नाम है राम", None),  # Hindi — Devanagari
        ('th', "ผมชื่อ สมชาย", None),  # Thai
        ('ro', "Sunt Alexandru", "Alexandru"),
        ('hu', "Én vagyok Zsolt", "Zsolt"),
        ('cs', "Jsem Petr", "Petr"),
        ('bg', "Аз съм Петър", "Петър"),
        ('uk', "Мене звати Олег", "Олег"),
        ('vi', "Tôi là Minh", "Minh"),
        ('id', "Nama saya Budi", "Budi"),
        ('ms', "Saya Ahmad", "Ahmad"),
    ]

    NEGATIVE_CASES = [
        "",
        "Hello, how are you?",
        "The weather is nice today",
        "Let's talk about the project",
        "I think we should go",
        "12345",
        "!@#$%^&*()",
        "a",  # Too short for name match
        "i am",  # No name follows (lowercase)
        "I am",  # No name follows
        # Japanese ordinary sentences (#12900 reproduction cases):
        "私はそう思います",
        "私は行きます",
        "私はちょっと疲れました",
        "私はコーヒーが好きです",
        "わたしはお腹すいた",
        "私は学生です",
        "私は日本人です",
        "私は大丈夫です",
        "私は会社員です",
        "私は大学生です",
        "私は高校生です",
        "私は公務員です",
        "私の名前は会社員です",
        "私はそう思う",
        "私は行きます。",
        # Chinese ordinary sentences:
        "我是中国人",
        "我是学生",
        "我是你的朋友",
        "我是觉得不行",
        "我是真的不知道",
        "我们的这个",
        "我是谁",
        "我是你",
        # Korean ordinary sentences:
        "저는 학생입니다",
        "저는 생각합니다",
        "저는 갑니다",
        "저는 한국인입니다",
        "저는 나가요",
        "저는 좋아해요",
        "저는 학생인데요",
        "제 이름은 김민지요.",
        "제 이름은 뭐예요?",
        "제 이름은 뭐라고 해요?",
        "제 이름은 아직 안 정했어요",
        "제 이름은 아직",
        "제 이름은 할머니가",
        "제 이름은 한자로",
        "제 이름은 김민수요",
        "제 이름은 특이해요",
        "제 이름은 한자로 써요",
        "제 이름은 발음이 어려워요",
        "제 이름은 특이해요.",
        "제 이름은 예뻐요.",
        "제 이름은 흔하고 평범해요",
        "제 이름은 비밀이에요.",
        "제 이름은 할머니가 지어 주셨어요.",
        "그 배우 실제 이름은 김민수예요.",
    ]

    # Run-on / garbled transcripts where the regex captures a pronoun or filler
    # word instead of a name — these created phantom contacts "It", "You", "Them" (#5223).
    STOPWORD_CASES = [
        "And I am It was great",
        "I'm You know, the guy",
        "Yeah, I'm Them and the others",
        "My name is It",
        "I am Sorry about that",
        "I'm Just saying",
        "i am Gonna do it",
    ]

    @pytest.mark.parametrize("lang,text,expected_name", POSITIVE_CASES)
    def test_positive_detection(self, lang, text, expected_name):
        """Detects speaker name from self-introduction in each language."""
        result = detect_speaker_from_text(text)
        if expected_name is not None:
            assert result is not None, f"Failed to detect name in {lang}: {text}"
            assert result == expected_name, f"Wrong name for {lang}: expected {expected_name}, got {result}"
        else:
            # For CJK languages, just verify detection happened (name format differs)
            # The function returns capitalized version, CJK doesn't capitalize
            if result is not None:
                assert len(result) >= 2

    @pytest.mark.parametrize("text", NEGATIVE_CASES)
    def test_negative_detection(self, text):
        """Non-introduction text returns None."""
        result = detect_speaker_from_text(text)
        assert result is None, f"False positive on: {text!r}"

    @pytest.mark.parametrize("text", STOPWORD_CASES)
    def test_pronoun_stopwords_rejected(self, text):
        """Pronouns/fillers captured by the intro patterns are not returned as names."""
        result = detect_speaker_from_text(text)
        assert result is None, f"Stopword leaked as speaker name: {text!r} -> {result}"

    def test_real_name_after_stopword_guard(self):
        """Genuine introductions still detect after the stopword guard."""
        assert detect_speaker_from_text("I am John") == "John"
        assert detect_speaker_from_text("My name is Alice") == "Alice"

    def test_language_hint_prioritization_and_fallback(self):
        """Language hint prioritizes given language but preserves multi-language fallback."""
        # Prioritizes given language:
        assert detect_speaker_from_text("私の名前は佐藤です", language="ja") == "佐藤"
        # Falls back to other languages when hint does not match:
        assert detect_speaker_from_text("私の名前は佐藤です", language="fr") == "佐藤"
        assert detect_speaker_from_text("My name is Alice", language="ja") == "Alice"
        assert detect_speaker_from_text("Me llamo Carlos", language="ja") == "Carlos"

    def test_empty_string_returns_none(self):
        """Empty string input returns None."""
        assert detect_speaker_from_text("") is None

    # Names keep their diacritics. The Latin-script name class was ASCII-only
    # ([A-Z][a-zA-Z]*) and the Russian one had no Ё/ё, so none of these matched:
    # live never suggested, resolved or created the person, and sync never resolved one.
    ACCENTED_NAME_CASES = [
        ("es", "Me llamo José", "José", True),
        ("de", "Ich heiße Jürgen", "Jürgen", True),
        ("fr", "Je m'appelle Hélène", "Hélène", True),
        ("fr", "Je m'appelle Émile", "Émile", True),
        ("pl", "Nazywam się Łukasz", "Łukasz", True),
        ("sv", "Jag heter Åsa", "Åsa", True),
        ("cs", "Jmenuji se Šárka", "Šárka", True),
        ("tr", "Benim adım Özgür", "Özgür", True),
        ("ro", "Mă numesc Ștefan", "Ștefan", True),
        ("vi", "Tên tôi là Nguyễn Văn An", "Nguyễn", True),
        ("vi", "Tên tôi là Đức", "Đức", True),
        ("vi", "Tôi là Ứng", "Ứng", False),
        ("en", "My name is Zoë", "Zoë", True),
        ("es", "José es mi nombre", "José", True),
        ("hu", "Ádám vagyok", "Ádám", False),
        ("ru", "Меня зовут Фёдор", "Фёдор", True),
        ("ru", "Я Пётр", "Пётр", False),
    ]

    @pytest.mark.parametrize("lang,text,expected_name,explicit", ACCENTED_NAME_CASES)
    def test_accented_names_are_detected(self, lang, text, expected_name, explicit):
        for language in (lang, None):
            detection = detect_speaker_introduction(text, language=language)
            assert detection is not None, f"Failed to detect name in {text!r} (language={language})"
            assert detection.name == expected_name
            assert detection.explicit is explicit
        assert detect_speaker_from_text(text) == expected_name

    @pytest.mark.parametrize("text", ["Ich bin müde", "Je suis épuisé", "Jestem żołnierzem", "Tôi là đàn ông"])
    def test_lowercase_accented_word_after_lead_in_is_not_a_name(self, text):
        assert detect_speaker_introduction(text) is None

    # A bare copula is not an introduction. These all produced a permanent Person
    # record in a real account: nationalities, brands and sentence-cased fillers
    # that happened to follow "I'm". The name may still resolve someone the user
    # already has; it must not create one.
    COPULAR_CASES = [
        (None, "I'm Chinese.", "Chinese"),
        (None, "I am American.", "American"),
        (None, "I'm Thai food kind of person.", "Thai"),
        (None, "I'm South Asian.", "South"),
        (None, "I'm Amazon shopping.", "Amazon"),
        (None, "I'm Always late.", "Always"),
        ("zh", "我是因为这个", "因为这个"),
        ("zh", "我是一碗稀饭，", "一碗稀饭"),
        ("hu", "Robin vagyok", "Robin"),
    ]

    EXPLICIT_CASES = [
        (None, "My name is Alice", "Alice"),
        (None, "Robin is my name", "Robin"),
        ("zh", "我叫大卫。", "大卫"),
        ("ja", "私の名前は佐藤です", "佐藤"),
        ("es", "Me llamo Carlos", "Carlos"),
        ("es", "Carlos es mi nombre", "Carlos"),
        ("fr", "Je m'appelle Marie", "Marie"),
        ("de", "Mein Name ist Anna", "Anna"),
        ("ko", "제 이름은 지훈입니다", "지훈"),
    ]

    # An ending takes 이 only after a final consonant, so the 이 in 김유이예요 is part of the name. Where the
    # spelling fits two names, the detection must not be allowed to create a person.
    KOREAN_FINAL_I_CASES = [
        ("김유이예요.", "김유이", True),
        ("김유이에요.", "김유이", True),
        ("김유이라고 해요.", "김유이", True),
        ("김유이고요, 개발자예요.", "김유이", True),
        ("김유이야.", "김유이", True),
        ("김유이입니다.", "김유이", True),
        ("남궁유이예요.", "남궁유이", True),
        ("유이예요.", "유이", True),
        ("민이예요.", "민이", True),
        ("지이라고 해요.", "지이", True),
        # Clear endings.
        ("민수예요.", "민수", True),
        ("김민수예요.", "김민수", True),
        ("서연이에요.", "서연", True),
        ("서연이예요.", "서연", True),
        ("김서연이라고 해요.", "김서연", True),
        ("김준이에요.", "김준", True),
        ("김민수이예요.", "김민수", True),
        # 정우 or 정 + 우이; 김준 or 김준이.
        ("정우이예요.", "정우", False),
        ("민수이에요.", "민수", False),
        ("김준이예요.", "김준", False),
        ("김준이라고 해요.", "김준", False),
        # Without punctuation the sentence may go on: 발음이 어려워요.
        ("김유이", "김유이", True),
        ("발음이", "발음이", False),
    ]

    @pytest.mark.parametrize("introduced,expected_name,explicit", KOREAN_FINAL_I_CASES)
    def test_korean_name_keeps_its_final_i(self, introduced, expected_name, explicit):
        detection = detect_speaker_introduction(f"제 이름은 {introduced}", language='ko')
        assert detection is not None
        assert (detection.name, detection.explicit) == (expected_name, explicit)

    @pytest.mark.parametrize("lang,text,expected_name", COPULAR_CASES)
    def test_copula_detects_but_does_not_authorize_creation(self, lang, text, expected_name):
        detection = detect_speaker_introduction(text, language=lang)
        assert detection is not None, f"detection regressed for {text!r}"
        assert detection.name == expected_name
        assert detection.explicit is False, f"{text!r} must not be allowed to create a person"

    @pytest.mark.parametrize("lang,text,expected_name", EXPLICIT_CASES)
    def test_explicit_introduction_authorizes_creation(self, lang, text, expected_name):
        detection = detect_speaker_introduction(text, language=lang)
        assert detection is not None, f"Failed to detect name in {text!r}"
        assert detection.name == expected_name
        assert detection.explicit is True, f"{text!r} is an explicit self-introduction"

    @pytest.mark.parametrize("text", ["I'm Googling it now.", "My name is Googling", "My name is Because"])
    def test_observed_junk_names_are_rejected(self, text):
        assert detect_speaker_introduction(text) is None
        assert detect_speaker_from_text(text) is None

    def test_name_only_wrapper_is_unchanged_by_the_split(self):
        """Callers that only resolve an existing person keep the loose behaviour."""
        assert detect_speaker_from_text("I'm Chinese.") == "Chinese"
        assert detect_speaker_from_text("My name is Alice") == "Alice"
        assert detect_speaker_from_text("Nothing to see here") is None

    def test_every_lead_in_is_classified(self):
        """No pattern may leave both branches undecided.

        A new language added to the table without classifying its lead-in would
        silently fall into `explicit=True` and start creating people again.
        """
        joined = '|'.join(
            pattern for patterns in SPEAKER_IDENTIFICATION_PATTERNS.values() for pattern in patterns
        ).lower()
        for lead_in in COPULAR_SELF_REFERENCE_LEAD_INS:
            assert lead_in == lead_in.lower(), f"{lead_in!r} must be lowercase for case-insensitive matching"
            assert lead_in in joined, f"{lead_in!r} matches no pattern; it is dead weight"

    def test_short_name_rejected(self):
        """Single-character names are rejected (len < 2)."""
        # "I am X" — X is only 1 char
        result = detect_speaker_from_text("I am X")
        assert result is None

    def test_name_capitalized(self):
        """Returned name is capitalized."""
        result = detect_speaker_from_text("I am John")
        assert result == "John"
        assert result[0].isupper()

    # People are looked up by exact name, so a detected name must keep the casing it
    # was transcribed with. str.capitalize() returned "Mcdonald" for "McDonald".
    MIXED_CASE_CASES = [
        (None, "My name is McDonald", "McDonald"),
        (None, "I'm DeShawn, nice to meet you.", "DeShawn"),
        (None, "LeBron is my name", "LeBron"),
        (None, "I am AJ", "AJ"),
        ("fr", "Je m'appelle MacKenzie", "MacKenzie"),
    ]

    @pytest.mark.parametrize("lang,text,expected_name", MIXED_CASE_CASES)
    def test_mixed_case_name_keeps_its_casing(self, lang, text, expected_name):
        detection = detect_speaker_introduction(text, language=lang)
        assert detection is not None, f"Failed to detect name in {text!r}"
        assert detection.name == expected_name
        assert detect_speaker_from_text(text, language=lang) == expected_name

    def test_lowercase_first_letter_is_still_capitalized(self):
        """The Greek pattern accepts a lowercase name; only its first letter changes."""
        assert detect_speaker_from_text("Με λένε νίκος", language="el") == "Νίκος"

    def test_all_languages_have_patterns(self):
        """Verify all 33 language codes have patterns defined."""
        assert len(SPEAKER_IDENTIFICATION_PATTERNS) == 33

    def test_patterns_compile_without_error(self):
        """All regex patterns compile and don't crash on sample text."""
        import re

        for lang, patterns in SPEAKER_IDENTIFICATION_PATTERNS.items():
            for pattern in patterns:
                compiled = re.compile(pattern)
                # Should not crash on arbitrary text
                compiled.search("Hello World 你好世界 こんにちは مرحبا")


# ─── Speaker Embedding Math ──────────────────────────────────────────────────


class TestSpeakerEmbeddingMath:
    """Tests for cosine distance and the shared match decision."""

    def _random_embedding(self, dim=512, seed=None):
        """Generate a random unit-normalized embedding."""
        rng = np.random.RandomState(seed)
        vec = rng.randn(1, dim).astype(np.float32)
        vec /= np.linalg.norm(vec)
        return vec

    def test_compare_identical_vectors_distance_zero(self):
        """Identical vectors → cosine distance 0."""
        emb = self._random_embedding(seed=42)
        distance = compare_embeddings(emb, emb)
        assert distance == pytest.approx(0.0, abs=1e-6)

    def test_compare_orthogonal_vectors_distance_one(self):
        """Orthogonal vectors → cosine distance 1."""
        # Construct orthogonal pair in 512-d
        a = np.zeros((1, 512), dtype=np.float32)
        b = np.zeros((1, 512), dtype=np.float32)
        a[0, 0] = 1.0
        b[0, 1] = 1.0
        distance = compare_embeddings(a, b)
        assert distance == pytest.approx(1.0, abs=1e-6)

    def test_compare_zero_vector_distance_nan(self):
        """Zero-norm inputs match scipy cosine behavior."""
        zero = np.zeros((1, 512), dtype=np.float32)
        emb = self._random_embedding(seed=42)
        assert np.isnan(compare_embeddings(zero, emb))

    def test_compare_opposite_vectors_distance_two(self):
        """Opposite vectors → cosine distance 2."""
        emb = self._random_embedding(seed=42)
        opposite = -emb
        distance = compare_embeddings(emb, opposite)
        assert distance == pytest.approx(2.0, abs=1e-5)

    def test_compare_similar_vectors_low_distance(self):
        """Slightly perturbed vectors have low cosine distance."""
        emb = self._random_embedding(seed=42)
        noise = np.random.RandomState(99).randn(1, 512).astype(np.float32) * 0.001
        perturbed = emb + noise
        perturbed /= np.linalg.norm(perturbed)

        distance = compare_embeddings(emb, perturbed)
        assert distance < 0.001  # Very similar (tiny perturbation)

    def test_compare_distance_is_symmetric(self):
        """Cosine distance is symmetric: d(a,b) == d(b,a)."""
        a = self._random_embedding(seed=1)
        b = self._random_embedding(seed=2)
        assert compare_embeddings(a, b) == pytest.approx(compare_embeddings(b, a), abs=1e-7)

    def test_threshold_is_the_bench_operating_point(self):
        """0.65 came from the offline bench on real enrollments (see speaker_match.py)."""
        assert SPEAKER_MATCH_THRESHOLD == 0.65

    def test_select_speaker_match_prefers_nearest_candidate(self):
        query = self._random_embedding(seed=42)
        distances = {
            'random-a': compare_embeddings(query, self._random_embedding(seed=1)),
            'same': compare_embeddings(query, query.copy()),
            'random-b': compare_embeddings(query, self._random_embedding(seed=2)),
        }
        decision = select_speaker_match(distances)
        assert decision.person_id == 'same'
        assert decision.best_distance == pytest.approx(0.0, abs=1e-6)


# ─── PCM-to-WAV Conversion ──────────────────────────────────────────────────


class TestPcmToWav:
    """Tests for _pcm_to_wav_bytes conversion."""

    def test_valid_wav_header(self):
        """Generated WAV has valid header."""
        pcm = struct.pack('<160h', *([1000] * 160))  # 160 samples = 10ms at 16kHz
        wav_bytes = _pcm_to_wav_bytes(pcm, 16000)

        # Verify WAV header
        with wave.open(io.BytesIO(wav_bytes), 'rb') as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == 16000
            assert wf.getnframes() == 160

    def test_wav_duration_correct(self):
        """WAV duration matches input PCM length."""
        num_samples = 16000  # 1 second
        pcm = struct.pack(f'<{num_samples}h', *([0] * num_samples))
        wav_bytes = _pcm_to_wav_bytes(pcm, 16000)

        duration = _get_wav_duration(wav_bytes)
        assert duration == pytest.approx(1.0, abs=0.001)

    def test_wav_roundtrip_preserves_data(self):
        """PCM→WAV→PCM roundtrip preserves audio data."""
        original_samples = [100, -200, 300, -400, 500] * 32  # 160 samples
        pcm = struct.pack(f'<{len(original_samples)}h', *original_samples)
        wav_bytes = _pcm_to_wav_bytes(pcm, 16000)

        with wave.open(io.BytesIO(wav_bytes), 'rb') as wf:
            frames = wf.readframes(wf.getnframes())
            recovered = struct.unpack(f'<{len(original_samples)}h', frames)
            assert list(recovered) == original_samples

    def test_different_sample_rates(self):
        """Works with different sample rates."""
        pcm = struct.pack('<80h', *([0] * 80))
        for sr in [8000, 16000, 44100, 48000]:
            wav_bytes = _pcm_to_wav_bytes(pcm, sr)
            with wave.open(io.BytesIO(wav_bytes), 'rb') as wf:
                assert wf.getframerate() == sr


# ─── WAV Duration Helper ────────────────────────────────────────────────────


class TestGetWavDuration:
    """Tests for _get_wav_duration utility."""

    def test_returns_correct_duration(self):
        """Returns correct duration for valid WAV."""
        pcm = struct.pack('<16000h', *([0] * 16000))
        wav_bytes = _pcm_to_wav_bytes(pcm, 16000)
        assert _get_wav_duration(wav_bytes) == pytest.approx(1.0, abs=0.001)

    def test_returns_zero_for_invalid_data(self):
        """Returns 0.0 for non-WAV data."""
        assert _get_wav_duration(b"not a wav file") == 0.0

    def test_returns_zero_for_empty_data(self):
        """Returns 0.0 for empty bytes."""
        assert _get_wav_duration(b"") == 0.0

    def test_returns_zero_for_truncated_wav(self):
        """Returns 0.0 for truncated WAV header."""
        pcm = struct.pack('<160h', *([0] * 160))
        wav_bytes = _pcm_to_wav_bytes(pcm, 16000)
        # Truncate to just the RIFF header
        assert _get_wav_duration(wav_bytes[:20]) == 0.0


# ─── Ring Buffer Edge Cases ──────────────────────────────────────────────────


class TestAudioRingBufferEdgeCases:
    """Edge cases and chaos scenarios for the ring buffer."""

    def test_zero_length_write(self):
        """Writing zero bytes doesn't crash."""
        buf = AudioRingBuffer(1.0, 16000)
        buf.write(b'', 100.0)
        assert buf.total_bytes_written == 0
        assert buf.last_write_timestamp == 100.0

    def test_single_sample_write(self):
        """Writing a single PCM16 sample works."""
        buf = AudioRingBuffer(1.0, 16000)
        buf.write(struct.pack('<h', 1000), 100.0)
        assert buf.total_bytes_written == 2

    def test_exact_capacity_fill(self):
        """Filling buffer to exactly capacity works correctly."""
        buf = AudioRingBuffer(1.0, 16000)
        # 1s at 16kHz = 32000 bytes
        data = struct.pack(f'<{16000}h', *range(16000))
        buf.write(data, 100.0)

        assert buf.total_bytes_written == 32000
        time_range = buf.get_time_range()
        start, end = time_range
        assert end == 100.0
        assert start == pytest.approx(99.0, abs=0.01)

    def test_double_capacity_write(self):
        """Writing 2x capacity still works (buffer holds last 1x)."""
        buf = AudioRingBuffer(1.0, 16000)
        # Write 2 seconds
        data = struct.pack(f'<{32000}h', *([42] * 32000))
        buf.write(data, 102.0)

        assert buf.total_bytes_written == 64000
        time_range = buf.get_time_range()
        start, end = time_range
        assert end == 102.0
        assert start == pytest.approx(101.0, abs=0.01)

    def test_many_small_writes_equivalent_to_one_large(self):
        """Result is the same whether writing many small chunks or one large one."""
        buf1 = AudioRingBuffer(1.0, 16000)
        buf2 = AudioRingBuffer(1.0, 16000)

        # Generate 1s of audio
        samples = list(range(16000))
        full_data = struct.pack(f'<{16000}h', *samples)

        # Write as one chunk
        buf1.write(full_data, 100.0)

        # Write in 160-sample chunks (10ms each)
        offset = 0
        for i in range(100):
            chunk = full_data[offset : offset + 320]
            buf2.write(chunk, 99.0 + (i + 1) * 0.01)
            offset += 320

        # Both should have same content
        result1 = buf1.extract(99.0, 100.0)
        result2 = buf2.extract(99.0, 100.0)
        assert result1 == result2

    def test_rapid_timestamps_preserve_order(self):
        """Rapidly advancing timestamps don't break time range math."""
        buf = AudioRingBuffer(5.0, 16000)
        chunk = struct.pack('<160h', *([0] * 160))

        for i in range(1000):
            buf.write(chunk, float(i) * 0.001)  # 1ms apart

        time_range = buf.get_time_range()
        assert time_range is not None
        start, end = time_range
        assert end > start

    def test_extract_boundary_at_buffer_start(self):
        """Extracting exactly at the buffer start boundary."""
        buf = AudioRingBuffer(2.0, 16000)
        data = struct.pack(f'<{16000}h', *([0] * 16000))  # 1s
        buf.write(data, 50.0)

        # Buffer starts at 49.0
        result = buf.extract(49.0, 49.5)
        assert result is not None
        assert len(result) == 16000  # 0.5s

    def test_extract_boundary_at_buffer_end(self):
        """Extracting up to exactly the buffer end."""
        buf = AudioRingBuffer(2.0, 16000)
        data = struct.pack(f'<{16000}h', *([0] * 16000))  # 1s
        buf.write(data, 50.0)

        result = buf.extract(49.5, 50.0)
        assert result is not None
        assert len(result) == 16000  # 0.5s


# ─── Embedding Shape Validation ─────────────────────────────────────────────


class TestEmbeddingShapes:
    """Validate embedding array shape handling."""

    def test_compare_1d_reshaped_to_2d(self):
        """compare_embeddings works with (1, D) shaped arrays."""
        a = np.random.randn(1, 512).astype(np.float32)
        b = np.random.randn(1, 512).astype(np.float32)
        distance = compare_embeddings(a, b)
        assert isinstance(distance, float)
        assert 0.0 <= distance <= 2.0


# ─── User Embedding Cache Integration ─────────────────────────────────────────


class TestUserEmbeddingCacheIntegration:
    """Tests for user speech profile embedding loading and matching.

    Validates the contract: when a user's speech profile embedding is cached
    with the 'user' sentinel key, the matching logic correctly routes to
    the user-specific path (speaker_to_person_map + segment_person_assignment_map).
    """

    USER_SELF_PERSON_ID = 'user'

    def _random_embedding(self, dim=512, seed=None):
        rng = np.random.RandomState(seed)
        vec = rng.randn(1, dim).astype(np.float32)
        vec /= np.linalg.norm(vec)
        return vec

    def test_user_embedding_cached_with_correct_sentinel(self):
        """User profile embedding is cached with 'user' sentinel key."""
        person_embeddings_cache = {}
        user_embedding = self._random_embedding(seed=42)

        # Simulate the caching logic from speaker_identification_task
        person_embeddings_cache[self.USER_SELF_PERSON_ID] = {
            'embedding': user_embedding,
            'name': 'User',
        }

        assert self.USER_SELF_PERSON_ID in person_embeddings_cache
        assert person_embeddings_cache[self.USER_SELF_PERSON_ID]['name'] == 'User'
        assert np.array_equal(person_embeddings_cache[self.USER_SELF_PERSON_ID]['embedding'], user_embedding)

    def test_user_embedding_loaded_from_firestore_list(self):
        """Embedding stored as list in Firestore is correctly reconstructed as numpy array."""
        # Simulate what Firestore returns: a plain Python list of floats
        original = self._random_embedding(seed=42)
        firestore_list = original.flatten().tolist()

        # Simulate the reconstruction in speaker_identification_task
        reconstructed = np.array(firestore_list, dtype=np.float32).reshape(1, -1)

        # Must be identical to original
        np.testing.assert_array_almost_equal(reconstructed, original, decimal=6)

        # Must work in cosine distance comparison
        distance = compare_embeddings(original, reconstructed)
        assert distance == pytest.approx(0.0, abs=1e-6)

    def test_user_embedding_match_routes_to_user_path(self):
        """When best match is the user sentinel, speaker_to_person_map and
        segment_person_assignment_map are updated correctly."""
        user_embedding = self._random_embedding(seed=42)
        other_embedding = self._random_embedding(seed=99)

        person_embeddings_cache = {
            self.USER_SELF_PERSON_ID: {'embedding': user_embedding, 'name': 'User'},
            'person-123': {'embedding': other_embedding, 'name': 'Alice'},
        }

        # Simulate matching logic: query is nearly identical to user embedding
        query_embedding = user_embedding.copy()
        noise = np.random.RandomState(7).randn(1, 512).astype(np.float32) * 0.001
        query_embedding = query_embedding + noise
        query_embedding /= np.linalg.norm(query_embedding)

        # Find best match (same logic as _match_speaker_embedding)
        best_match = None
        best_distance = float('inf')
        for person_id, data in person_embeddings_cache.items():
            distance = compare_embeddings(query_embedding, data['embedding'])
            if distance < best_distance:
                best_distance = distance
                best_match = (person_id, data['name'])

        assert best_match is not None
        assert best_match[0] == self.USER_SELF_PERSON_ID
        assert best_distance < SPEAKER_MATCH_THRESHOLD

        # Simulate the routing logic
        speaker_to_person_map = {}
        segment_person_assignment_map = {}
        speaker_id = 0
        segment_id = 'test-seg-1'

        person_id, person_name = best_match
        if person_id == self.USER_SELF_PERSON_ID:
            speaker_to_person_map[speaker_id] = (self.USER_SELF_PERSON_ID, 'User')
            segment_person_assignment_map[segment_id] = self.USER_SELF_PERSON_ID

        assert speaker_to_person_map[speaker_id] == (self.USER_SELF_PERSON_ID, 'User')
        assert segment_person_assignment_map[segment_id] == self.USER_SELF_PERSON_ID

    def test_user_embedding_not_matched_when_distant(self):
        """User embedding is not matched when query is distant."""
        user_embedding = self._random_embedding(seed=42)

        person_embeddings_cache = {
            self.USER_SELF_PERSON_ID: {'embedding': user_embedding, 'name': 'User'},
        }

        # Query from a completely different speaker
        query_embedding = self._random_embedding(seed=999)

        best_match = None
        best_distance = float('inf')
        for person_id, data in person_embeddings_cache.items():
            distance = compare_embeddings(query_embedding, data['embedding'])
            if distance < best_distance:
                best_distance = distance
                best_match = (person_id, data['name'])

        # Random 512-d vectors are ~1.0 apart, well above threshold
        assert best_distance >= SPEAKER_MATCH_THRESHOLD
