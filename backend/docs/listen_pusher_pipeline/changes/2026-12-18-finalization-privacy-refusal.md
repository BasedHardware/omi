# Terminal privacy refusals in durable finalization

The [finalization worker](../conversation-lifecycle.md#21-durable-finalization-ownership) registers retained batch recordings after the discard decision and before writing preview results. Completed replays still register when required. The existing registration transaction owns the privacy decision and its five-minute refresh window. No additional privacy check runs. An admitted registration can survive a later lost persistence race, and retrying registration reuses its durable receipt.

Cloud Tasks and live pusher treat every `BatchPrivacyBlocked` reason as terminal, including `privacy_generation_changed` during a purge. The worker returns HTTP 200 `dropped` or 409 on lost ownership. Pusher acknowledges a fence only after commit and logs a hashed job ID and bounded reason. Neither spends a processing retry, records a processing failure, or dead-letters the refusal. Other errors keep their existing retry policy.

For `account_deleted`, the lease transaction closes the job without reading or writing the conversation. For other refusals, it checks the conversation binding and revision before marking a still-current processing row `failed` with `finalization_failure_code=batch_privacy_blocked`. This replaces waiting for orphan recovery to generate a title. It writes no result or derived content. Already delivered fanout instead closes as success with a separate `privacy_outcome`, preserving the receipt on replay.

SCA-5952 and SCA-9807 ship in the Python workers without a flag. Reverting SCA-9807 restores post-persistence registration and live-push retries. Existing terminal records are unchanged.
