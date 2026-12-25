# A manual merge keeps audio an automatic merge has not copied yet

An automatic merge commits the words first and copies the folded conversation's audio afterwards. Until the copy's
receipt (`sync_bridge_audio_target` with a matching `sync_bridge_cleaned_revision`) is written, that audio may exist
only in the folded conversation's own folder. A manual merge started in that time copied the folders of the selected
conversations only, and its cleanup then erased the folded one's folder too: the words stayed and the audio was gone.

`perform_merge_async` (`utils/conversations/merge_conversations.py`) now also copies the folder of every folded
conversation without such a receipt. Audio that was already copied is not copied twice, and a copy that fails stops
the merge before anything is erased. The cost is one three-field read for each folded conversation.
Test: `tests/unit/test_merge_donor_audio.py`.
