import logging
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import numpy as np
import pytest

from config.batch_pipeline_providers import ProviderConfig
from diarizer import cohere2_pod as pod
from diarizer.batch_pipeline import PipelineWorker
from diarizer.cohere2_vllm import CohereVLLMWords, ENDPOINT, repetition_loop_kind, timed_words
from diarizer.cohere2_vllm_server import VERSION, install_alignment
from utils.batch_pipeline.cohere_text import alignment_text, segment_text
from utils.batch_pipeline.contracts import Priority, WorkItem, WorkResult
from utils.batch_pipeline.word_validation import BatchValidationError


def row(word, start: float = 0.0, end: float = 0.2):
    return dict(word=word, start=start, end=end)


@pytest.mark.parametrize(
    'text, rows, expected_check',
    [
        ('東京', [row('東')], 'transcript_mismatch'),
        ('東京', [row('東京')], 'coarse_token'),
        ('東京', [row('東'), row('京', 0.1, 0.4)], 'overlap'),
        ('日本', [row('日', 0.5, 0.6), row('本')], 'validate_words'),
        ('東', [row('東', 0.0, 0.0)], 'nonpositive_duration'),
        ('東', [row('東', 0.0, float('nan'))], 'validate_words'),
        ('東', [row('東', 0.0, 1.1)], 'validate_words'),
        ('hi', [], 'unaligned_text'),
        ('', [row('東')], 'response_shape'),
        ('東', [{'word': '東'}], 'response_shape'),
        (None, [], 'response_shape'),
    ],
)
def test_refuse_partial_coarse_or_invalid_alignment(text, rows, expected_check, caplog):
    with caplog.at_level(logging.WARNING, logger='diarizer.cohere2_vllm'):
        with pytest.raises(BatchValidationError):
            timed_words(dict(text=text, words=rows), 1.0)
    assert any(f'check={expected_check}' in rec.getMessage() for rec in caplog.records)
    for rec in caplog.records:
        msg = rec.getMessage()
        assert '東京' not in msg and '日本' not in msg and 'hi' not in msg


def test_empty_window_and_stray_punctuation_return_empty_list():
    assert timed_words({'text': '', 'words': []}, 20.0) == []
    assert timed_words({'text': '   ', 'words': []}, 20.0) == []
    assert timed_words({'text': '...', 'words': []}, 20.0) == []
    assert timed_words({'text': '。', 'words': []}, 20.0) == []


def test_multi_window_chunk_survives_empty_window_and_fails_only_when_all_empty():
    """Regression for SCA-11838 5% canary (38dce4cf6c): one empty window must not discard other windows."""
    # Three 10 s speech windows separated by 12 s gaps inside one 60 s chunk.
    spans = [(2.0, 8.0), (22.0, 28.0), (42.0, 48.0)]
    item = WorkItem('seg-empty-win', 'owner1', 0, 'memory:audio', 60.0, Priority.FRESH, shadow=True)
    samples = np.zeros(16000 * 60, np.float32)

    def make_worker(window_outputs):
        engine = Mock(vocabularies=None)
        engine.transcribe_batch.return_value = window_outputs
        saved = {}
        worker = PipelineWorker(
            config=ProviderConfig(words='cohere2', window_seconds=90, context_seconds=2),
            decode=lambda _: samples,
            vad=lambda _: spans,
            language_of=lambda _: 'ja',
            words_providers={'cohere2': engine},
            diarizers={'pyannote': lambda _: {'turns': [{'start': 0.0, 'end': 60.0, 'speaker': 'S0'}]}},
            persist=lambda it, payload: saved.setdefault(it.segment_id, payload) and 'memory:result',
        )
        return worker, saved

    # 1. Middle window is empty ([]), outer two windows have words -> chunk succeeds with outer words intact.
    worker_ok, saved_ok = make_worker(
        [
            [{'word': '東', 'timestamp': [2.5, 2.7]}, {'word': '京', 'timestamp': [2.7, 2.9]}],
            [],
            [{'word': '日', 'timestamp': [2.5, 2.7]}, {'word': '本', 'timestamp': [2.7, 2.9]}],
        ]
    )
    (res_ok,) = worker_ok.process_batch([item])
    assert isinstance(res_ok, WorkResult) and res_ok.outcome == 'success'
    assert [w['word'] for w in saved_ok[item.segment_id]['words']] == ['東', '京', '日', '本']

    # 2. All three windows empty -> chunk fails (never publishes empty success when VAD found speech).
    worker_fail, saved_fail = make_worker([[], [], []])
    results_fail = worker_fail.process_batch([item])
    assert not any(isinstance(r, WorkResult) for r in results_fail)
    assert item.segment_id not in saved_fail


def test_frame_quantization_clamp_at_tail_and_chunk_seam():
    """Regression for SCA-11838 5% canary (a8dc75cb4b): 80 ms frame rounding past duration or chunk seam."""
    # Tail quantization: 69.820 s audio -> ceil(69.82 / 0.08) * 0.08 = 69.84 s (0.02 s overshoot <= 0.08 s).
    words = timed_words(
        {'text': '東京', 'words': [row('東', 69.60, 69.76), row('京', 69.76, 69.84)]},
        69.820,
    )
    assert words[-1]['timestamp'] == [69.76, 69.820]

    # Internal vLLM chunk seam: chunk 0 last frame ends at 29.76 s while chunk 1 starts at 29.73 s.
    seam = timed_words(
        {'text': '東京', 'words': [row('東', 29.60, 29.76), row('京', 29.73, 29.90)]},
        60.0,
    )
    assert seam == [
        {'word': '東', 'timestamp': [29.60, 29.73]},
        {'word': '京', 'timestamp': [29.73, 29.90]},
    ]

    # Overshoot larger than one 80 ms encoder frame is still rejected.
    with pytest.raises(BatchValidationError):
        timed_words({'text': '東', 'words': [row('東', 69.60, 69.92)]}, 69.820)


def test_repetition_loops_rejected_even_when_aligned_while_normal_speech_passes(caplog):
    """Regression for SCA-11838 5% canary (4b59b5bf4e, b08b1e6b0b) and shorter aligned loops."""
    # Unaligned runaway loops (exact prod canary shapes: 600-char punctuation & 505-char CJK).
    for sample, expected_loop in [
        ('.' * 600, 'punctuation_loop'),
        ('あ' * 505, 'ngram_loop'),
        ('ありがとう。' * 8, 'ngram_loop'),
        ('yeah ' * 10, 'ngram_loop'),
        ('thank you very much ' * 6, 'ngram_loop'),
    ]:
        assert repetition_loop_kind(sample) == expected_loop
        with caplog.at_level(logging.WARNING, logger='diarizer.cohere2_vllm'):
            with pytest.raises(BatchValidationError) as exc:
                timed_words({'text': sample, 'words': []}, 20.0)
        assert exc.value.reason == 'word_clock'

    # Shorter repetition loop that STILL fits inside num_frames and comes back with word timestamps
    # must still be rejected so invented loops never pass as good transcripts.
    aligned_loop_text = 'ありがとう。' * 8
    aligned_loop_tokens = alignment_text(aligned_loop_text).split()
    aligned_loop_rows = [row(tok, i * 0.2, i * 0.2 + 0.16) for i, tok in enumerate(aligned_loop_tokens)]
    with pytest.raises(BatchValidationError) as exc:
        timed_words({'text': aligned_loop_text, 'words': aligned_loop_rows}, 20.0)
    assert exc.value.reason == 'word_clock'

    # Legitimate natural repetitions, numbers, and structured schedules must not trigger loop detection.
    for legit in [
        'はい、はい、はい、わかりました。明日の会議の件ですよね。',
        'no no no wait let me check that again please',
        'あはははは、本当ですか？それすごいですね。',
        '予算は100000円です。',
    ]:
        assert repetition_loop_kind(legit) is None

    schedule = ''.join(f'{i}日の会議は午後{i % 5 + 1}時からです。' for i in range(1, 16))
    schedule_tokens = alignment_text(schedule).split()
    schedule_rows = [row(tok, i * 0.14, i * 0.14 + 0.12) for i, tok in enumerate(schedule_tokens)]
    assert len(timed_words({'text': schedule, 'words': schedule_rows}, 30.0)) == len(schedule_tokens)

    # Brief natural backchannel repetition inside a long fully CTC-aligned window (SCA-11838 02:05Z 300s chunk)
    # must pass instead of rejecting all temperatures, while large aligned loops or partially-aligned loops still fail.
    natural_rep = (
        '昨日の打ち合わせで決まった仕様について順番に確認していきます。'
        'まず最初の項目ですが、データベースの移行手順は金曜日の夜に実施する予定です。'
        + ('はいはい' * 6)
        + 'そうですね、了解しました。次に監視アラートのしきい値と通知先の担当者についても'
        '全員で認識を合わせておきましょう。最後にリリース当日のチェックリストを共有します。'
    )
    assert repetition_loop_kind(natural_rep, aligned=False, duration=100.0) == 'ngram_loop'
    assert repetition_loop_kind(natural_rep, aligned=True, duration=100.0) is None
    natural_tokens = alignment_text(natural_rep).split()
    natural_rows = [row(tok, i * 0.25, i * 0.25 + 0.15) for i, tok in enumerate(natural_tokens)]
    assert len(timed_words({'text': natural_rep, 'words': natural_rows}, 100.0)) == len(natural_tokens)

    # Partially aligned loop (only a small prefix of words returned by CTC) stays on the strict detector.
    partial_rows = natural_rows[:10]
    with pytest.raises(BatchValidationError) as exc:
        timed_words({'text': natural_rep, 'words': partial_rows}, 100.0)
    assert exc.value.reason == 'word_clock'

    # Embedded aligned loop ('ありがとう。' * 8 = 48 chars >= 36) inside a long fully-aligned window is rejected.
    embedded_aligned_loop = natural_rep + ('ありがとう。' * 8)
    embedded_tokens = alignment_text(embedded_aligned_loop).split()
    embedded_rows = [row(tok, i * 0.2, i * 0.2 + 0.15) for i, tok in enumerate(embedded_tokens)]
    with pytest.raises(BatchValidationError) as exc:
        timed_words({'text': embedded_aligned_loop, 'words': embedded_rows}, 100.0)
    assert exc.value.reason == 'word_clock'

    # Embedded aligned word loop (>= 14 repeated words) inside a long fully-aligned window is rejected.
    word_prefix = 'we reviewed the release checklist and confirmed every deployment step works properly today '
    embedded_word_loop = word_prefix + ('thank you ' * 7) + 'and then we closed the meeting cleanly.'
    word_tokens = alignment_text(embedded_word_loop).split()
    word_rows = [row(tok, i * 0.5, i * 0.5 + 0.4) for i, tok in enumerate(word_tokens)]
    with pytest.raises(BatchValidationError) as exc:
        timed_words({'text': embedded_word_loop, 'words': word_rows}, 100.0)
    assert exc.value.reason == 'word_clock'


def test_temperature_retry_breaks_greedy_loop_without_retrying_empty(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_COHERE2_VLLM_URL', ENDPOINT)
    client = Mock()
    monkeypatch.setattr(httpx, 'Client', Mock(return_value=client))
    fallbacks = []
    monkeypatch.setattr(
        'diarizer.cohere2_vllm.record_fallback',
        lambda **kwargs: fallbacks.append(kwargs),
    )
    provider = CohereVLLMWords()
    samples = np.zeros(16000 * 2, np.float32)

    # 1. Greedy T=0 hits a 505-char loop -> retries at T=0.2 and recovers valid aligned Japanese.
    seen_temps = []

    def reply_recover(url, data, files):
        seen_temps.append(data['temperature'])
        if data['temperature'] == '0':
            return Mock(json=lambda: {'text': 'あ' * 505, 'words': []})
        return Mock(json=lambda: {'text': '東京', 'words': [row('東', 0.1, 0.3), row('京', 0.3, 0.5)]})

    client.post.side_effect = reply_recover
    (recovered,) = provider.transcribe_batch([samples])
    assert seen_temps == ['0', '0.2']
    assert recovered == [{'word': '東', 'timestamp': [0.1, 0.3]}, {'word': '京', 'timestamp': [0.3, 0.5]}]
    assert len(fallbacks) == 1 and fallbacks[-1]['outcome'] == 'recovered'

    # 2. Clean empty window at T=0 returns [] immediately with zero retries and no fallback event.
    seen_temps.clear()

    def reply_empty(url, data, files):
        seen_temps.append(data['temperature'])
        return Mock(json=lambda: {'text': '', 'words': []})

    client.post.side_effect = reply_empty
    (empty,) = provider.transcribe_batch([samples])
    assert seen_temps == ['0']
    assert empty == []
    assert len(fallbacks) == 1

    # 3. Persistent loop across all temperatures records exhausted fallback and returns word_clock.
    seen_temps.clear()

    def reply_stuck(url, data, files):
        seen_temps.append(data['temperature'])
        return Mock(json=lambda: {'text': '.' * 600, 'words': []})

    client.post.side_effect = reply_stuck
    (stuck,) = provider.transcribe_batch([samples])
    assert seen_temps == ['0', '0.2', '0.4', '0.6', '0.8']
    assert isinstance(stuck, BatchValidationError) and stuck.reason == 'word_clock'
    assert len(fallbacks) == 2 and fallbacks[-1]['outcome'] == 'exhausted'

    # 4. Sticky loop that survives 0.2/0.4 recovers at 0.6.
    seen_temps.clear()

    def reply_recover_warm(url, data, files):
        seen_temps.append(data['temperature'])
        if data['temperature'] in ('0', '0.2', '0.4'):
            return Mock(json=lambda: {'text': 'あ' * 505, 'words': []})
        return Mock(json=lambda: {'text': '東京', 'words': [row('東', 0.1, 0.3), row('京', 0.3, 0.5)]})

    client.post.side_effect = reply_recover_warm
    (recovered_warm,) = provider.transcribe_batch([samples])
    assert seen_temps == ['0', '0.2', '0.4', '0.6']
    assert recovered_warm == [{'word': '東', 'timestamp': [0.1, 0.3]}, {'word': '京', 'timestamp': [0.3, 0.5]}]
    assert len(fallbacks) == 3 and fallbacks[-1]['outcome'] == 'recovered'


def test_fleurs_ja_00_punctuation_alignment_and_timed_words_regression():
    """Regression for SCA-11838 live probe failure on fleurs-ja-00.wav.

    Cohere 2B decodes Japanese middle dots (・) and ASCII parentheses around kanji
    (バジャン(聖火)を). Previously alignment_text split ・, ( and ) into standalone
    punctuation-only tokens that CTC dropped, and timed_words rejected the whole
    window via raw string equality.
    """
    sample = (
        '多くの場合、海外のギャップイヤーコースに入学することで、企画後に実際に大学に進学しやすくなります。'
        '興味をそそられる村を30分ほど散策するのは価値があります。'
        '日本には約7,000の島々があり、その最大は本州列島で、世界で7番目に大きい島とされています。'
        '全国から集まった有名な歌手たちが、シュリー・シャムの足元にバジャン(聖火)を捧げました。'
        'イスラエルは、この協定が結ばれれば、10年間にわたる教国での駐留継続を要求するとしていますが、'
        'その一方でパレスチナ自治政府が同意している駐在期間は5年間のみです。'
    )
    tokens = alignment_text(sample).split()
    # Katakana middle dot, double hyphen, and parentheses stay bound to spoken characters.
    assert 'ー・' in tokens and '(聖' in tokens and '火)' in tokens
    assert '・' not in tokens and '(' not in tokens and ')' not in tokens
    assert alignment_text('ア゠イ') == 'ア゠ イ'
    assert 'シュリー・シャムの足元に' in segment_text(' '.join(tokens))

    # 1. Punctuation-bound tokens from updated alignment_text pass timed_words.
    bound_rows = [row(tok, i * 0.2, i * 0.2 + 0.16) for i, tok in enumerate(tokens)]
    result = timed_words({'text': sample, 'words': bound_rows}, 60.0)
    assert len(result) == len(tokens)

    # 2. Even if CTC drops standalone punctuation tokens (exact live failure shape),
    # NFKC alphanumeric parity still accepts valid aligned words without losing speech.
    stripped_tokens = [tok.replace('・', '').replace('(', '').replace(')', '') for tok in tokens]
    dropped_rows = [row(tok, i * 0.2, i * 0.2 + 0.16) for i, tok in enumerate(stripped_tokens)]
    result_dropped = timed_words({'text': sample, 'words': dropped_rows}, 60.0)
    assert len(result_dropped) == len(stripped_tokens)


def test_loopback_only(monkeypatch):
    for url in ['https://example.org', ENDPOINT + '@example.org', '', 'http://localhost:8000']:
        monkeypatch.setenv('BATCH_PIPELINE_COHERE2_VLLM_URL', url)
        with pytest.raises(ValueError, match='loopback'):
            CohereVLLMWords()
    monkeypatch.setenv('BATCH_PIPELINE_COHERE2_VLLM_URL', ENDPOINT)
    monkeypatch.setenv('BATCH_PIPELINE_COHERE2_CONCURRENCY', '8')
    with pytest.raises(ValueError, match='concurrency'):
        CohereVLLMWords()


def test_http_protocol_and_isolation(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_COHERE2_VLLM_URL', ENDPOINT)
    client = Mock()
    constructor = Mock(return_value=client)
    monkeypatch.setattr(httpx, 'Client', constructor)
    provider = CohereVLLMWords()
    constructor.assert_called_once_with(trust_env=False, follow_redirects=False, timeout=180)
    samples = np.zeros(16000, np.float32)
    assert provider.transcribe_batch([]) == []
    with pytest.raises(RuntimeError):
        provider.transcribe_batch([samples], before_launch=Mock(side_effect=RuntimeError))
    client.post.assert_not_called()

    def reply(url, data, files):
        assert url == ENDPOINT and data['timestamp_granularities[]'] == 'word'
        assert data['model'] == 'cohere' and data['response_format'] == 'verbose_json'
        wav = files['file'][1]
        assert wav.startswith(b'RIFF')
        if not wav[-1]:
            raise httpx.ReadTimeout('private')
        return Mock(json=lambda: dict(text='東京', words=[row(' 東'), row('京', 0.2, 0.3)]))

    client.post.side_effect = reply
    bad, good = provider.transcribe_batch([samples, samples + 0.25])
    assert isinstance(bad, BatchValidationError) and 'private' not in str(bad)
    assert good == [{'word': '東', 'timestamp': [0, 0.2]}, {'word': '京', 'timestamp': [0.2, 0.3]}]


def test_version_and_alignment_contract():
    class Aligner:
        def __call__(self, text, scores, language):
            return text, scores, language

    module = SimpleNamespace(CohereASRWordAligner=Aligner)
    with pytest.raises(RuntimeError):
        install_alignment(module, 'different')
    with pytest.raises(RuntimeError):
        install_alignment(SimpleNamespace(), VERSION)
    with pytest.raises(RuntimeError):
        install_alignment(SimpleNamespace(CohereASRWordAligner=type('Bad', (), {'__call__': lambda self: 1})), VERSION)
    install_alignment(module, VERSION)
    assert module.CohereASRWordAligner()('東京。 Hello 한국어', 7, 'ja') == ('東 京。 Hello 한국어', 7, 'en')


def test_unhealthy_server_stops_pumps_first(monkeypatch):
    started = []
    stopped = []

    def start(args, **kwargs):
        started.append(args[-1])
        return Mock(poll=lambda: None, terminate=lambda: stopped.append(args[-1]))

    monkeypatch.setattr(pod.signal, 'signal', Mock())
    monkeypatch.setattr(pod.time, 'sleep', Mock())
    monkeypatch.setattr(pod.subprocess, 'Popen', start)
    monkeypatch.setattr(pod, 'server_ready', Mock(side_effect=[False, True, False, False, False]))
    with pytest.raises(RuntimeError, match='unhealthy'):
        pod.main()
    assert started == ['diarizer.cohere2_vllm_server', '--pumps']
    assert stopped == started[::-1]
