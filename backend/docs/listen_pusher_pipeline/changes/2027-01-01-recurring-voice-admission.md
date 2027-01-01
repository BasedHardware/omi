# Recurring voices follow final-pass admission

The second cohort check used the same hash and defaulted to 100%. Removing it preserves
the default for eligible conversations. The [speaker switch](../speakers.md#recurring-voice-admission)
still stops learning, matching and suggestions. The [admission tests](../../../tests/unit/test_recurring_voices.py)
cover excluded owners, resolved conversations and the independent switch.
