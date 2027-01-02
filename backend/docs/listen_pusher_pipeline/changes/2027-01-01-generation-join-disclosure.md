# Recheck conversation speech before generation and automatic joins

Generation and automatic joins now check the current conversation, recording claims, deletion markers and
speech intervals before using a transcript or related context. Incomplete evidence stops that use. Manual
merges verify the destination through claim transfer so retained tasks can follow the surviving conversation.

This changes no wire format or rollout flag. The [generation tests](../../../tests/integration/test_generation_ownership_emulator.py)
exercise withdrawal during processing and task delivery across a merge.
