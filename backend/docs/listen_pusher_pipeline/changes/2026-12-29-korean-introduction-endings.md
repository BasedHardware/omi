# Korean endings in introduced names

[Introduction detection](../speakers.md) no longer returns the ending that follows a
Korean name: "제 이름은 민수라고 해요" gives `민수`, not `민수라고`. After "제 이름은" the name
must be followed by a known ending or by punctuation, so "제 이름은 아직 안 정했어요" no
longer creates a person. "저는" still only looks up a person the user already has. This
ships with the backend without a flag.

See `test_korean_introduction_creates_only_the_name` in
`backend/tests/unit/test_live_speaker_person_creation.py`.
