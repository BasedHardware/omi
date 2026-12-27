# Keep phone-file lines the final transcript does not cover

Python compares each phone-file line with nearby final speech on the recording clock. A line stays when few
of its words and character sequences recur nearby and the final transcript is sparse during the line itself.
Character density also helps with scripts without spaces. A replay replaces its own earlier output.

Only a line proved to come from a phone file can stay. `sync:` scopes and the `sync` timing store prove it. A
`final:batch:` line looks the same whether a phone piece or a server unit wrote it, so each landing lists its unit on
the recording in `record_landed_units`, with the projection revision. Before the first landing no server unit has
written, and while the list has the recording's own revision it is complete: a batch line of any other unit is a phone
line, also when its file arrived after a landing. With an older recording, a landing by other code or a merged
recording the origin is unknown, and the line is replaced as before. The comparison uses only the stored lines and
incoming transcript. Admission, Go publication, partial gap filling and storage are unchanged.

Kept lines retain their citation IDs, and a named speaker or the owner stays named. In a recording without
protected edits, a kept line whose voice has no name is stored as `BATCH_UNASSIGNED_<line id>`, which the apps
show as "Speaker", so it adds no numbered speaker. A protected pass continues to promote speakers only, so raw
speech cannot appear beside a correction. Keeping a line does not reopen a completed summary. Deleted recordings
remain ineligible. Recordings with deleted spans follow the previous replacement rules because uploaded speech
can be on a different clock.

The ops kill switch `RECORD_UPLOAD_WORDS_ENABLED` defaults on. Set it to `false` on Python projection workers
to restore midpoint replacement. Toggling the switch does not rewrite previous landings.

Readback: `omi_record_upload_lines_total{result}` counts compared lines as kept or by the check that replaced them, and
`omi_record_upload_line_landings_total` counts landings with a line to compare. Neither carries text or an identifier.
