# Conversation life model

Four small, exact models of what can happen to a conversation: speech and late speech arrive, merges and splits move
words, notes and tasks are written and written again, and a person edits, shares, deletes and restores. TLC visits every
order of those events, with workers that die between two steps or run twice. Each action cites the code it stands for;
when that code changes order, change the action too.

| Model | What it covers |
|---|---|
| `Words` | Words of two recordings through automatic merge, manual merge, late words (Python sync and Go Batch), delete, discard and restore |
| `Cards` | One live recording that is split into cards, joined and extended while the person edits and deletes cards; two builders at once |
| `Notes` | Title, notes and tasks of a conversation and of the one it is merged into: first notes, refresh, reprocess, manual merge |
| `Views` | The conversation row, the search index, the share hint and the shared link |

## Run it

Needs Java and `tla2tools.jar` from the TLA+ project's releases (v1.8.0). The jar is not kept here.

    ./check.sh path/to/tla2tools.jar

It checks that every configuration holds, then switches off each safeguard in turn and prints the shortest order of
events that breaks a promise. It fails if a fault is not caught. About two and a half minutes on four cores.

## What each promise rests on

| Promise | Checked by | Rests on |
|---|---|---|
| What a person typed stays | `TitleKept`, `TaskKept`, `EditedStay` | `CarryEdits`: a manual merge takes typed values over in the commit that empties the source. `TitleReread`: the notes are saved over the title as it is then. `RowFence`, `KeepEdited`: a card changed since it was read is not replaced, and an edited one is not dissolved. |
| Every word is in one visible conversation | `NeverLost`, `NothingLeft`, `EveryLineShown` | `LateSeesSeal`: late words avoid a source whose words a merge has taken. `SealComparesWords`: a merge starts again when a source gained words. |
| Deleted stays deleted | `StaysDeleted`, `NoEcho`, `NothingAfterDelete`, `DeletedStay`, `NoGhost` | `KeepRedirect`, `MarkLeft`: every merged source leads to the merged conversation or carries its deletion mark. `RefuseHeld`, `SealSeesDelete`: a delete during a merge has one answer. `CheckMark`, `MarkFence`: derived writes read the mark in their own transaction. `SpansStay`: a deleted card's lines are recorded on the recording. |
| Notes come in the end | `NotesOrDebt`, and `WordsLive`, `NotesLive` | `MergeOwes`, `RevisionFence`. Also that sweeps keep running and that no more than the configured number of workers die. |
| A task is created once | `OnceOnly`, `TaskKept` | `MoveTasks`, `PersonsStay`, `EnrollFirst`, `Reread` |
| All views agree | `LinkAgrees`, `NoDeletedFound` | `SearchHydrates`, `LinkChecksRow`, `LinkFindsOwner`: search results and shared links are read from the row. |

`CascadeDonors`, `SealComparesWords`, `TitleReread`, `RevisionFence`, all switches of `Cards` and all switches of `Views`
are deliberate faults that the code never had. The others are faults it had.

## Known to fail

`SearchAgrees` does not hold and is not in `Views.cfg`. Two quick edits can reach the search index in the wrong order:
Edit(x) Look(x) Edit(y) Look(y) Put(y) Put(x). Search then finds the conversation by its old title until the next write.
It shows the right title, and never a deleted conversation. The header of `utils/conversations/typesense_index.py` says
why the writes are not in order yet. With `ReadAgain = TRUE`, a writer that reads the row again after its write, it holds.

## Not modelled

- Audio, photos, memories, folder counts and the live recording's own steps before its words are stored.
- Summary, speaker, star and folder edits. They travel with the title in the same commits; tests cover them.
- Refinement of finished cards (`v3/refinement.py`), backfill and re-derive, and a manual merge of cards.
- Words and cards together: a recording shown as cards that also takes part in an automatic merge.
- A worker that is frozen past its lease and wakes in the middle of a step, and older versions during a rollout.
- A worker that dies in a rewrite after the old generated tasks are deleted and before the new ones are created.
