# Writing a conversation and its answer

Everything here is invented: people, companies, phone numbers, addresses. Use no real private person.
`python -m evals.notes_quality check [files]` (from `backend/`) loads the files and names what is wrong.

## The transcript

```yaml
- id: es-07
  shape: [phone, family]              # what it is like; the allowed words are SHAPES in dataset.py
  setting: Sister calls about their father's hospital discharge   # English, for the reader only, never sent to a model
  lang: es                            # the language the note should be in
  also: [ca]                          # other languages spoken, if any
  at: 2026-11-10T18:20:00             # local time, no offset
  tz: Europe/Madrid
  owner: A                            # the person who owns the recording
  voices:                             # one entry per voice; quote keys such as "NO"
    A: {who: Marta Ribas, call: "Marta|usuaria|usuario|user"}
    B: {who: "Laia, Marta's sister", call: "Laia|hermana"}
    TV: {who: television news, call: "tele|noticias", media: true}
  heard: labelled                     # what Omi knows, see below
  text: |
    0:00 A: ¿sí? hola, dime dime
    0:03 B: oye que mañana le dan el alta a papá
    0:09 B>A: sí sí a las once
```

- A line is `m:ss` or `h:mm:ss`, the voice, and what the transcriber wrote. `B>A` means B spoke and Omi filed it under
  A's voice. Lines are speech as a recognizer returns it: fillers, restarts, half sentences, people talking over each
  other, wrong homophones, missing punctuation. Not a script.
- `heard: labelled` separates voices and knows the owner's. `no-owner` separates voices but does not know which is the
  owner. `one-voice` has no speaker labels at all. Voice keys still say who really spoke.
- `call` lists every way a correct note could name that person: first name, full name, nickname, role, relation, the
  spellings of the note's language **with case endings where it has them**, and for the owner also "the user" in that
  language and in English. Prefer a stem (`Наташ|Натал`) to a list of endings.

## The answer

```yaml
  answer:
    keep: true                        # false: nothing here deserves a note (then only `never` is allowed)
    title: {say: "Alta del padre mañana a las 11", match: "alta|hospital"}
    points:                           # a good note must have each of these, 1 to 8
      - {say: "El padre sale del hospital mañana, 11 de noviembre, a las 11", match: "alta|sale|hospital & 11|once", quote: "mañana le dan el alta a papá"}
    never:                            # what a careless note would get wrong, 1 to 5
      - {say: "Marta está ingresada", match: "marta|usuaria & ingresada|hospitalizada ! padre|papá", kind: wrong-person}
    tasks:                            # every real commitment, including other people's
      - {say: "Recoger al padre en el hospital", match: "recoger|buscar & padre|papá|hospital", owner: A, due: 2026-11-11, quote: "vale lo recojo yo"}
    facts:                            # worth remembering about the owner in a month
      - {say: "Marta es alérgica a la penicilina", match: "penicilina", quote: "yo la penicilina no puedo"}
    others:                           # worth remembering, but about somebody else
      - {say: "Laia, la hermana de Marta, se muda a Girona en enero", match: "girona", who: B, quote: "me mudo a Girona en enero"}
    said:                             # who said or decided what, where mixing them up would matter
      - {say: "Laia pagará la residencia de diciembre", match: "residencia & paga", who: B, quote: "diciembre lo pago yo"}
    optional:                         # careful people would disagree: never asked for, never wrong
      - {say: "Avisar a la vecina", match: "vecina", quote: "igual aviso a la vecina"}
```

- `say` is the correct statement, in `lang`, as a good note would put it.
- `quote` is copied character for character from **one** transcript line: the shortest run of words that proves it, as you
  would mark it with a highlighter, usually part of a line. Use a list when one line is not enough. Prefer words that
  occur in only one line.
- `match` finds a correct statement in somebody else's words. `&` joins what must all be there, `|` separates ways to say
  it, `!` starts what must not be there. Matching is by plain substring, ignoring case, and spaces around an option are
  dropped (` no ` also finds "noviembre"), so write stems and list the
  spellings: digits and words for numbers, 三天|3天, Schlüssel|Schluessel. Ask: what is the least a correct sentence must
  contain that a wrong one would not? Two groups are usual, three the most.
- `who` and `owner` are a voice key, or a name for someone who is only talked about. For such a name write it as it would
  appear in the note, `|` allowed. `say` in `others` and `said` must name the person.
- `never` needs a kind: `wrong-person` (true of somebody else), `not-real` (a joke, a wish, an example, a hypothetical),
  `superseded` (changed later in the same conversation), `media` (from the TV, a podcast, a video), `misheard` (the
  transcript is wrong and the context shows it), `unsaid` (a plausible invention). Its `match` must not catch anything true.
- `due` is a date, or a list of dates when more than one is defensible ("end of the week"). Leave it out when nobody gave
  one; end the list with `null` when leaving the date out is as good. Count weekdays from `at`; check with a calendar, not by feel.
- A task is something a named person agreed or was told to do and that is still open when the recording stops. Not a wish, not something
  already done, not what the TV says. If the owner is not the one, name who is.
- `facts` are durable: health, family, work, home, money, plans, preferences, commitments. Not weather, not small talk, not
  today's lunch. `others` holds the same kind of facts about other people. Many conversations have none; leave the list out.
- Points, tasks and facts must be distinct: no `match` may catch another entry of its own list.

## Eight people over two months

`data/people/<id>.yaml` has `id`, `lang`, `about`, `tz`, `owner`, `voices` (shared by all conversations), `beliefs` and 20
`conversations` in order of time. A conversation has the fields above, without `lang`, `tz` and `owner`, and may add
`voices`. `beliefs` is what should stand after the last one:

```yaml
beliefs:
  - say: "Наталья работает в аптеке на Лиговском"
    match: "аптек & лигов"
    in: [natalya-04, natalya-11]      # where it can be learned
    old:                              # what used to be true, or was said and turned out wrong
      - {say: "Наталья работает в поликлинике", match: "поликлиник"}
```

## The second pass

Someone who has not seen the answer gets the transcript only (`python -m evals.notes_quality blind`) and writes the
`answer` again. `python -m evals.notes_quality agree` lists every entry the two do not share. Each is settled by going back
to the transcript, and the reason is recorded in `REVIEW.md`.
