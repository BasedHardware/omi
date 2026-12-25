# Speech without spaces keeps its language and its memories

Thai, Lao, Khmer, Burmese, Tibetan, Chinese and Japanese put no spaces between words, so a rule that splits on
spaces hears one word in a whole sentence.

- **Recording language.** The Modulate language vote (`utils/stt/pre_recorded.py`, Go `adapters/speech`) counts words
  with `v3/word_floor.text_word_count`. When a recording holds such a script, speech time decides before the count.
  Recordings in spaced scripts vote as before.
- **Floors.** `word_floor` also counts Lao, Khmer, Burmese and Tibetan letters. The memory floor
  (`l1_admission`) uses this counter instead of its own.

No flag. Evidence: `tests/unit/test_language_text_rules.py` and Go `platform/scriptwords`, which read the same 300
invented texts.
