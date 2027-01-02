# Vendor replies are counted by the language they came back in

`omi_batch_pipeline_vendor_language_total{provider, language, outcome}` counts one per Modulate or Soniox reply with
words, in Python (`utils/batch_pipeline/language_metrics.py`) and in workerd
(`cmd/workerd/session_language_hint.go`). `language` is the requested language and `outcome` is `same`, `other` or
`unknown`. The [transcription result](../batch-pipeline.md) itself does not change.

- The language with the most text in the reply decides. `unknown` means that the vendor named none. The stored result
  language cannot answer this: it falls back to the requested language when the vendor names none.
- Only the requested languages that our own model cannot serve are counted, a fixed list shared by both engines.
  Automatic, multilingual and our own model's languages are not.
- The labels hold no text, account or recording, and every series starts at zero because the exporter drops a series'
  first sample.
- The outcome is the vendor's own label. It says nothing about whether the words are right.
