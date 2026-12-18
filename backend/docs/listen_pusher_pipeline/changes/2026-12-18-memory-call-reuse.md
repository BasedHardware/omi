## Skip repeated memory work after conversation capture

SCA-9685 keeps the notes writer and memory intake separate. A transcript can gain display translations after successful extraction. The L1 worker now checks whether removing those translations alone reproduces the previous input hash. It can then leave the existing memories intact. No new content is stored.

The [reuse switch](../audio-custody-and-playback.md#repeat-work-cuts-plan-v3-default-off) also covers identical profile merges and successful halves of L2 retries. An ambiguous batch still retries both halves. All results still pass through the existing source and generation checks.

Run `python -m evals.memory_accuracy.call_reuse` in a configured backend environment for the paired synthetic replay. It checks one-shot notes messages, parsed items and routes with scripted model responses. The deliberately repeated examples measure eligible calls only. Use matched production gateway tokens per captured hour to estimate fleet impact.
