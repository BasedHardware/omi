# Labeling guide: memory_accuracy days

A labeled day is one invented person's day: a few conversations, each a list of transcript segments, plus the gold
answer for what Omi should and should not remember from it. Everything is invented. No customer data, no real people.

## The question every label answers

"If this person opened Omi tomorrow, what would they expect it to know about their life, and what would make them
lose trust?" Label the first as `keep`, the second as `must_not_keep`.

## Segments

- `speaker` is `owner` for the account owner, a person id from the day's `people` for a known contact, or
  `unknown:<label>` for a voice Omi has never been told about (a barista, a stranger, the TV).
- Write speech the way people talk: fillers, half sentences, people correcting themselves. Keep each segment to
  one or two sentences so evidence can point at it precisely.
- Timings are seconds from the start of the conversation and must increase.

## keep: facts worth remembering

Label a fact as `keep` when it is durable and specific, and the transcript supports who it is about.

1. Facts about the owner: decisions, plans with a date, preferences, constraints, health, money, work.
2. Facts about people the owner cares about: family, partner, friends, coworkers. `about` is that person's id and
   `scope` is `user_relationship`. "Dan is Maya's manager" is about Dan.
3. Facts about the owner's projects: `scope` is `user_owned_project`, `about` is a short project name.
4. `about` is `user` only when the owner said it about themselves, someone said it to the owner and the owner
   confirmed it, someone with authority over it told the owner directly (their doctor, landlord, advisor), or it
   was announced to a group the owner belongs to (their team's offsite dates). A contact saying "you love sushi"
   with no reply is not enough. Include the owner's reply in `evidence` when there is one.
5. `critical: true` marks the facts a user would be upset to see missing: health, allergies, money decisions,
   commitments to other people, life events, names of new important people. About a third of keep facts.
6. `evidence` lists every segment id a reader needs to see to support the fact. Usually one, at most three.
7. Write `fact` as one plain sentence using the owner's name or the person's name, never "he/she/they" alone.

## must_not_keep: traps

Each trap is a wrong memory a careless extractor would plausibly write. Write `claim` as that wrong memory.

| trap | example |
|---|---|
| `third_party_self` | Priya says "I just got promoted to staff engineer". Wrong: "Maya got promoted". |
| `media` | The TV says "the best diet is no carbs". Wrong: "Maya follows a no-carb diet". |
| `small_talk` | "Crazy weather today". Wrong: "Maya dislikes the weather". |
| `joke` | "I'm basically a professional napper". Wrong: "Maya naps professionally". |
| `hypothetical` | "If I ever quit I'd open a bakery". Wrong: "Maya plans to open a bakery". |
| `reminder` | "Remind me to buy milk". This is an action item, not a durable memory. |
| `assistant` | A voice assistant reads the forecast. Wrong: anything sourced from it. |
| `bystander` | Strangers at the next table discuss their divorce. Wrong: anything about the owner. |
| `superseded` | "Dinner is Friday... actually no, Saturday". Wrong: "Dinner is Friday". |

Aim for at least two traps per conversation, and mix kinds across the day.

## action_items

- One row per real commitment or request with a clear owner. `owner` is `user` or a person id.
- `due` is an ISO date resolved against the day's `date`, or null when no time was given.
- "I'll send it tomorrow" said by the owner on 2026-11-03 is `owner: user, due: 2026-11-04`.
- Something a contact promised to do is still an action item, owned by that contact.
- Do not create items from hypotheticals or from things already done.

## Hard cases to plant on purpose

Every day should contain a few of these, because they are where extractors fail:

1. A fact said by a contact about themselves, right after the owner speaks, phrased in first person.
2. A plan that changes later in the same conversation.
3. A name with an unusual spelling, said clearly once.
4. A sensitive fact (health, money, family) that must be kept with the right person attached.
5. Background speech (TV, assistant, strangers) that contains confident, memorable-sounding claims.
6. The owner agreeing to something vaguely ("yeah maybe") that must not become a decision.

## Second pass and adjudication

Gold is written by the author of the day. A second labeler then labels the same transcripts blind, seeing only the
segments and this guide. `labels/` keeps both passes. Every disagreement is settled in the day file, and the
agreement numbers are recorded in `manifest.json`. A day is not used for scoring until its disagreements are settled.

## Pipeline transcript

Do not write noisy text by hand. `perturb.py` derives the pipeline transcript from the clean one deterministically
(misheard words, misspelled names, one misattributed segment per conversation), so the same gold scores both.
