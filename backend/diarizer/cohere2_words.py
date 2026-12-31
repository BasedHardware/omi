"""Cohere Transcribe 2 for the dedicated batch worker. No hosted inference."""

from importlib import import_module
from typing import Any
import unicodedata

from diarizer import asr_spend
from utils.batch_pipeline.cohere_text import alignment_text
from utils.batch_pipeline.word_validation import BatchValidationError, ValidationReason

MODEL = 'CohereLabs/cohere-transcribe-2.0'
REVISION = 'e7a14c47621a0b2f905fe22e42f601ac0e218201'
LANGUAGES = frozenset({'ja', 'ko', 'zh', 'ar', 'vi'})


def _letters(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text) if c.isalnum())


class Cohere2Words:
    """Greedy BF16 transcription with native CTC clocks from the same encoder pass."""

    def __init__(self, model, processor, torch):
        self.model = model
        self.processor = processor
        self.torch = torch

    @classmethod
    def load(cls, torch, device):
        # Only the dedicated image has the cohere_asr_v2 Transformers runtime.
        transformers = import_module('transformers')
        # Offline lookup by Hub ID can silently substitute the decoder tokenizer
        # for alignment_tokenizer/. Resolve both from the same prewarmed snapshot.
        hub = import_module('huggingface_hub')
        snapshot = hub.snapshot_download(MODEL, revision=REVISION, local_files_only=True)
        processor = transformers.AutoProcessor.from_pretrained(snapshot)
        blank = processor.alignment_tokenizer.convert_tokens_to_ids(processor.word_start_token)
        if blank != 14964:  # Last class of this revision's 14965-way CTC head.
            raise ValueError('Cohere alignment tokenizer does not match the pinned CTC head')
        model = transformers.AutoModelForSpeechSeq2Seq.from_pretrained(
            snapshot, dtype=torch.bfloat16, attn_implementation='sdpa'
        )
        return cls(model.to(device).eval(), processor, torch)

    def transcribe_batch(self, samples, *, before_launch=None):
        if not samples:
            return []
        # The routing language is an eligibility check. Keep automatic language
        # detection for code switching and preserve chunk ownership in alignment.
        inputs = self.processor.apply_transcription_request(samples, language=None)
        audio_seconds = sum(map(len, samples)) / 16000
        with self.torch.inference_mode(), asr_spend.measure(
            self.torch, self.model, len(samples), audio_seconds=audio_seconds
        ) as outcomes:
            inputs = inputs.to(self.model.device, dtype=self.model.dtype)
            if before_launch is not None:
                before_launch()
            output = self.model.generate(**inputs, return_word_timestamp_logits=True)
            texts = self.processor.decode(output.sequences, skip_special_tokens=True)
            rows = self.processor.align_word_timestamps(
                [alignment_text(text) for text in texts],
                output.alignment_logits,
                inputs['attention_mask'],
                language='en',  # Whitespace CTC segmentation only. Decoding remains automatic.
                audio_chunk_index=inputs.get('audio_chunk_index'),
            )
        if len(rows) != len(samples):
            raise ValueError('Cohere result cardinality mismatch')
        result: list[list[dict[str, Any]] | BatchValidationError] = []
        for row in rows:
            if (
                row['alignment_error']
                or row['unaligned_words']
                or (row['text'].strip() and not row['chunks'])
                or _letters(row['text']) != _letters(''.join(chunk['text'] for chunk in row['chunks']))
            ):
                result.append(BatchValidationError(ValidationReason.WORD_CLOCK))
                if outcomes is not None:
                    outcomes.append('failed')
                continue
            result.append([{'word': chunk['text'], 'timestamp': list(chunk['timestamp'])} for chunk in row['chunks']])
            if outcomes is not None:
                outcomes.append('words' if row['chunks'] else 'empty')
        return result
