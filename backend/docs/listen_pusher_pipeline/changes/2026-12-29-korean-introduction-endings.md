# Korean endings in introduced names

[Introduction detection](../speakers.md) no longer returns the ending that follows a
Korean name: "제 이름은 민수라고 해요" gives `민수`, not `민수라고`. After "제 이름은" the name
must be followed by a known ending, by punctuation or by the end of the text, so "제 이름은
아직 안 정했어요" no longer creates a person. A name keeps its own final 이: "제 이름은
김유이예요" gives `김유이`. Where the spelling fits two names ("김준이라고 해요" is 김준 or 김준이),
the name is suggested but no person is created. "저는" still only looks up a person the
user already has. This ships with the backend without a flag.

See `test_korean_introduction_creates_only_the_name` in
`backend/tests/unit/test_live_speaker_person_creation.py`.
