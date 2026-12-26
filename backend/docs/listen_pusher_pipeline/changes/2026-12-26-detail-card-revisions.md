# Revisions for a conversation opened by its owner

For a detail read or its status poll, a claim that starts late can temporarily hide part of a
card. Python and Go return the card's own Firestore revision, star and folder with that view.
Once the claim catches up, Mac accepts the full card at the same revision. A source written
later would leave the temporary title in the cache.

When a removed interval reaches the card or any of its lines, deletion takes precedence.
The revision includes the latest write to the card, its resolved recordings and existing
neighbour deletion markers, even if a claim also starts late. On legacy cards that cannot
prove their claims, a deletion touching a line beyond the card's end hides the card too.
The legacy fallback gets no new fields.

This updates the [earlier revision rule](2026-12-25-rebuild-of-a-cut-card.md) for a late
claim. List pages and shared links keep their existing fields. The change uses the snapshots
already read and requires no rewrite. The Mac test covers metadata and segment replacement
separately. A nonempty segment list can replace older lines even when the title is retained.
