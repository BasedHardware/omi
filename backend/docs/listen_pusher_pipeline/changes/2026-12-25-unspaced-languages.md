# Speech without spaces keeps its language and its memories

Thai, Lao, Khmer, Burmese, Tibetan, Chinese and Japanese put no spaces between words, so a rule that splits on
spaces hears one word in a whole sentence.

- **Recording language.** A Modulate recording (`utils/stt/pre_recorded.py`, Go `adapters/speech`) takes the language whose
  unspaced speech has ten letters or more and over half the speech time (`word_floor.main_unspaced_language`). Every
  other recording votes as before.
- **Floors.** `word_floor` also counts Lao, Khmer, Burmese and Tibetan letters. The memory floor
  (`l1_admission`) uses this counter instead of its own. The short voice note exemption
  (`admission.short_manual_self_note`) still measures those four scripts in spaced phrases, so it is no narrower.

No flag. Evidence: `tests/unit/test_language_text_rules.py` and Go `platform/scriptwords`, which read the same 300
invented texts.
