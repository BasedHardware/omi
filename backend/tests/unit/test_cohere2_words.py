from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from config.batch_pipeline_providers import ProviderConfig
from diarizer import batch_pipeline_startup as startup
from diarizer.batch_pipeline import PipelineWorker
from diarizer.cohere2_words import Cohere2Words, LANGUAGES, MODEL, REVISION
from utils.batch_pipeline.cohere_text import alignment_text
from utils.batch_pipeline.contracts import Priority, WorkItem, WorkResult
from utils.batch_pipeline.word_validation import BatchValidationError, ValidationReason


class Inputs(dict):
    def to(self, device, dtype):
        return self


def adapter(rows):
    processor = Mock()
    processor.apply_transcription_request.return_value = Inputs(
        attention_mask='mask', audio_chunk_index=[(0, 0), (0, 1)]
    )
    processor.decode.return_value = ['東', '京']
    processor.align_word_timestamps.return_value = rows
    model = Mock()
    model.generate.return_value = SimpleNamespace(sequences='ids', alignment_logits='logits')
    return Cohere2Words(model, processor, SimpleNamespace(inference_mode=nullcontext))


def test_native_clocks_are_reassembled_by_source_and_gate_precedes_generation():
    chunks = [{'text': '東', 'timestamp': (0.0, 0.08)}, {'text': '京', 'timestamp': (1.0, 1.2)}]
    engine = adapter([dict(text='東京', chunks=chunks, alignment_error=None, unaligned_words=[])])
    samples = [np.zeros(32000, np.float32)]
    assert engine.transcribe_batch(samples, before_launch=engine.model.generate.assert_not_called) == [
        [{'word': '東', 'timestamp': [0.0, 0.08]}, {'word': '京', 'timestamp': [1.0, 1.2]}]
    ]
    engine.processor.apply_transcription_request.assert_called_once_with(samples, language=None)
    engine.model.generate.assert_called_once_with(
        attention_mask='mask', audio_chunk_index=[(0, 0), (0, 1)], return_word_timestamp_logits=True
    )
    engine.processor.align_word_timestamps.assert_called_once_with(
        ['東', '京'], 'logits', 'mask', language='en', audio_chunk_index=[(0, 0), (0, 1)]
    )


def test_refused_launch_never_generates():
    engine = adapter([])
    assert engine.transcribe_batch([]) == []
    with pytest.raises(RuntimeError, match='refused'):
        engine.transcribe_batch([[0]], before_launch=Mock(side_effect=RuntimeError('refused')))
    engine.model.generate.assert_not_called()


@pytest.mark.parametrize('changes', [{'chunks': []}, {'alignment_error': 'failed'}, {'unaligned_words': [{}]}])
def test_no_partial_transcripts(changes):
    row = dict(text='one', chunks=[{'text': 'one', 'timestamp': (0, 1)}], alignment_error=None, unaligned_words=[])
    first, second = adapter([row | changes, row]).transcribe_batch([[0], [1]])
    assert isinstance(first, BatchValidationError) and first.reason == 'word_clock'
    assert second == [{'word': 'one', 'timestamp': [0, 1]}]


def test_cardinality_checked():
    with pytest.raises(ValueError, match='cardinality'):
        adapter([]).transcribe_batch([[0]])


@pytest.mark.parametrize('language', sorted(LANGUAGES))
def test_only_positive_speech_reaches_cohere(language):
    engine = Mock(vocabularies=None)
    engine.transcribe_batch.return_value = [
        [{'word': 'speech', 'timestamp': [0.1, 0.2]}],
        BatchValidationError(ValidationReason.WORD_CLOCK),
    ]
    # The second span has positive float duration but rounds to zero samples.
    spans = [[], [(0.2, 0.200001)], [(0.0, 1.5)], [(0, 2)], [(0, 2)], [(0, 2)]]
    saved = {}
    worker = PipelineWorker(
        config=ProviderConfig(words='cohere2'),
        decode=lambda item: np.full(32000, int(item.segment_id), np.float32),
        vad=lambda samples: spans[int(samples[0])],
        language_of=lambda item: {'3': 'ru', '4': None}.get(item.segment_id, language),
        words_providers={'cohere2': engine},
        diarizers={'pyannote': lambda _: {'turns': []}},
        persist=lambda item, payload: saved.setdefault(item.segment_id, payload) and 'memory:result',
    )
    items = [WorkItem(str(i), f'owner{i}', 0, 'memory:audio', 2, Priority.FRESH, shadow=True) for i in range(6)]
    results = worker.process_batch(items)
    assert len(results) == 6
    assert {r.segment_id for r in results if isinstance(r, WorkResult)} == {'0', '1', '2'}
    engine.transcribe_batch.assert_called_once()
    batch = engine.transcribe_batch.call_args.args[0]
    assert len(batch) == 2 and np.all(batch[0] == 2) and np.all(batch[1] == 5)
    assert saved['0']['words'] == saved['1']['words'] == []
    assert saved['2']['words_provider'] == 'cohere2'


def test_load_cohere_without_parakeet(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_WORDS_PROVIDER', 'cohere2')
    monkeypatch.setenv('BATCH_PIPELINE_SHARED_EMBEDDING_TRUNK_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED', 'false')
    engine = Mock(vocabularies=None)
    monkeypatch.setattr(startup, 'torch', Mock())
    monkeypatch.setattr(startup, 'load_local_models', Mock(side_effect=AssertionError))
    monkeypatch.setattr(startup, 'load_pyannote_pair', Mock(return_value=(Mock(), Mock())))
    monkeypatch.setattr(Cohere2Words, 'load', Mock(return_value=engine))
    worker = startup.load_local_worker(Mock(), device='cuda:0', dtype='bfloat16', model_batch_size=8)
    assert worker.words is engine and worker.recover_words is None
    monkeypatch.setenv('BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED', 'true')
    with pytest.raises(ValueError, match='phrase boosting'):
        startup.load_local_worker(Mock(), device='cuda:0', dtype='bfloat16', model_batch_size=8)


def test_ctc_alignment_preserves_complete_cjk_characters_and_latin_words():
    assert alignment_text('文章です。测试123 pancakes!') == '文 章 で す。 测 试 123 pancakes!'
    assert alignment_text('한국어 테스트') == '한국어 테스트'


def test_silent_ctc_character_loss_is_rejected():
    row = dict(text='测试', chunks=[{'text': '试', 'timestamp': (0, 1)}], alignment_error=None, unaligned_words=[])
    (result,) = adapter([row]).transcribe_batch([[0]])
    assert isinstance(result, BatchValidationError) and result.reason == 'word_clock'


@pytest.mark.parametrize('blank', [14964, 13764])
def test_offline_snapshot_requires_alignment_tokenizer(monkeypatch, blank):
    hub, transformers = Mock(), Mock()
    hub.snapshot_download.return_value = '/cache/model'
    processor = transformers.AutoProcessor.from_pretrained.return_value
    processor.alignment_tokenizer.convert_tokens_to_ids.return_value = blank
    monkeypatch.setattr(
        'diarizer.cohere2_words.import_module', {'huggingface_hub': hub, 'transformers': transformers}.__getitem__
    )
    torch = Mock()
    if blank == 13764:
        with pytest.raises(ValueError, match='alignment tokenizer'):
            Cohere2Words.load(torch, 'cuda:0')
        transformers.AutoModelForSpeechSeq2Seq.from_pretrained.assert_not_called()
    else:
        Cohere2Words.load(torch, 'cuda:0')
        transformers.AutoModelForSpeechSeq2Seq.from_pretrained.assert_called_once_with(
            '/cache/model', dtype=torch.bfloat16, attn_implementation='sdpa'
        )
    hub.snapshot_download.assert_called_once_with(MODEL, revision=REVISION, local_files_only=True)
    transformers.AutoProcessor.from_pretrained.assert_called_once_with('/cache/model')
