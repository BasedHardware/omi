# Second pass and adjudication

1. Gold for all 10 days (`days/`) was drafted with Claude from `LABELING.md`.
2. `blind.py` exported the transcripts with no gold (`labels/blind/`). A separate Claude instance, which saw only those
   files and `LABELING.md`, labeled them independently (`labels/second_pass/`).
3. `agreement.py` scored the second pass against the author's gold with the same matcher used for model output.
   `agreement.json` is the agreement before adjudication, and `disagreements.jsonl` lists every difference.

## Agreement before adjudication

| | |
|---|---|
| Author keep facts the second pass also kept | 117 of 140 (83.6%) |
| Facts one labeler kept and the other marked must-not-keep | 0 |
| Facts only the second pass kept | 2 |
| Author action items the second pass also found | 55 of 58 (94.8%) |

The second pass kept fewer facts (120). No disagreement was about whether something is a trap. All of them were about
whether a smaller fact is worth remembering.

## Decisions

Added to gold, from the second pass:

1. day_04_c1: Walter can have a small drink a few times a week, but not on an empty stomach (his doctor's guidance).
2. day_09_c3: Ngozi is a data scientist (she says so on the date).

Removed from gold, not durable (an appointment that is already happening when it is mentioned):

1. day_08_c1: Liam has a physio appointment at 4pm on November 10.
2. day_10_c1: Henrik had a counselling session at 10am on November 12.

Kept as the author wrote them: the other 21 author-only facts. Each is a durable, specific fact a person would
expect Omi to know: a relative's diagnosis, a follow-up date, who someone's physiotherapist or counselor is, a
child's tournament date, a budget detail. The second labeler mostly folded them into neighbouring facts or skipped
them as minor.
