# Count stored uploads that nobody can open

A stored upload can hold a list of corrections that no longer decodes. Reading the row then raises, so nobody can open
it. The next upload of the same text fails before the check for deleted words. The client keeps its copy and asks again,
as before. But words that the owner deleted since stay in the row, and nothing said so.

`omi_from_segments_text_checks_total{outcome="left_alone",reason="unreadable"}` now counts these attempts. The log line
`from_segments_text_left_alone` carries a hash of the upload's id, so different hashes are different uploads. A read
that fails because the database is not reachable is not counted. The answer doesn't change. The owner can delete the row.

New tests also keep two promises of the
[previous change](2026-12-26-from-segments-keeps-deleted-parts-deleted.md): a conversation that kept deleted words,
because its owner edited it or its job had started, takes them along when its owner deletes it. The next uploads of the
same text are answered `deleted` and store nothing.
