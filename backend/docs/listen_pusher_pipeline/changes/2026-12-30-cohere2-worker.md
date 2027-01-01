# Dedicated Cohere batch worker qualification

The optional Cohere Transcribe 2 adapter reuses the batch admission, VAD, word
ownership and speaker pipeline. The loopback vLLM server aligns complete Han and kana characters
with the pinned CTC aligner and rejects an incompatible vLLM build at startup. The existing Parakeet image and route stay unchanged.
No deployment or traffic change is included. See the [provider contract](../batch-pipeline.md)
and [worker tests](../../../tests/unit/test_cohere2_words.py).

Python projection removes grouping spaces between adjacent Han and kana tokens
for every provider, matching Go. It keeps separate word clocks and speaker boundaries, including
in mixed-language speech. See the [projection test](../../../tests/unit/test_cohere2_projection.py).
