# Batch decision comparator

`Record` is the batch-decision/v1 wire contract. `Encode` returns an RFC 8785
record without a line terminator. Stream writers append one LF per record.
Numbers used as dynamic leaves should be decoded with `UseNumber`.
Seconds are strings with three fractional digits. Missing optional bag entries
are omitted. The reason and edit slots are nullable. An external interval is
null or a two-element array of upload-clock seconds.

`testdata/golden/*.events.json` are arrays of objects with `record` (the wire
object) and `canonical` (the expected UTF-8 JSON string, without LF). RIG-PY can
encode each record and compare with `canonical.encode("utf-8")`. Fixtures cover
all boundaries, UUID-like and numeric tokens, optional fields, and JCS ordering
and escaping. `TestGoldenRecords` checks the same bytes from Go.
