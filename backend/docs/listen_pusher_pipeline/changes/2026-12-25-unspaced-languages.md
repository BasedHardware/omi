# Speech without spaces keeps its language and its memories

Thai, Chinese and Japanese put no spaces between words, so a rule that splits on spaces hears one word in a whole sentence.

- **Recording language.** A Modulate recording (`utils/stt/pre_recorded.py`, Go `adapters/speech`) takes the language whose
  unspaced speech has ten letters or more and over half the speech time (`word_floor.main_unspaced_language`). Every
  other recording votes as before.
- **Memory floor.** `l1_admission` counts words with `v3/word_floor.text_word_count` instead of its own counter.

Lao, Khmer, Burmese and Tibetan are not supported yet: their texts are in the set, marked `supported: false`, with the
whitespace count they have today.

No flag. Evidence: `tests/unit/test_language_text_rules.py` and Go `platform/scriptwords`, which read the same 300
invented texts.
