# Omi Coach workflow parity

**Reason for existence.** Give maintainers a way to compare Omi Coach with the main Omi app using a recorded meeting, and decide which gaps to close without moving private data into the Omi account.

## Match the workflow, not the backend

Use [Omi’s memory-first loop](../../../PRODUCT.md) as the reference: capture, understand, remember, retrieve, and act. In Coach, one meeting should be useful after the call ends: find what was said, check the source, and review what to do next. Keep the signed bundle, local record ownership, and explicit sharing boundary described in [`OmiEntryPoint`](../Desktop/Sources/Startup/OmiEntryPoint.swift) and [`CoachStore`](../Desktop/Sources/MeetingCoach/CoachStore.swift). Account sync, the shared memory service, background cloud processing, and wearable capture are not part of this comparison.

| Step | Main Omi evidence | What Coach does today |
| --- | --- | --- |
| Capture | [`/v4/listen`](../../../backend/routers/transcribe.py) is a backend path; desktop also has [local transcription](../Desktop/Sources/LocalTranscriptionService.swift). | [`CoachCaptureSession`](../Desktop/Sources/MeetingCoach/CoachCaptureSession.swift) saves timestamped turns to the private store before emitting them. Microphone and system audio are channels, not speaker identities. Failed private transcription windows leave visible gaps. |
| Understand | The [conversation summary contract](../../../contracts/parity/conversation-summary.md) selects one primary summary and checks transcript references. | [`CoachCardEngine`](../Desktop/Sources/MeetingCoach/CoachCardEngine.swift) uses recent turns for live suggestions. [`CoachCommitmentExtractor`](../Desktop/Sources/MeetingCoach/CoachCommitmentExtractor.swift) proposes commitments. Neither produces a saved meeting recap. |
| Remember and retrieve | Omi has an [account-wide memory authority](../../../product/invariants/universal-memory-task-authority.md) and a [backend chat turn](../../../backend/utils/chat_turn.py). | [`CoachStore.searchEvidence`](../Desktop/Sources/MeetingCoach/CoachStore.swift) does bounded keyword matching over local transcript turns and non-dismissed chat quotes. [`CoachLocalAgent`](../Desktop/Sources/MeetingCoach/CoachLocalAgent.swift) filters citations to IDs read in the turn. It does not build a cross-meeting memory model. |
| Act | [INV-TASK-2](../../../product/invariants/task-capture-suggestion-only.md) separates desktop capture from task acceptance. | [`CoachWorkspace`](../Desktop/Sources/MeetingCoach/CoachWorkspace.swift) exposes pending candidates for review. Accepting a candidate creates the task. A chat-suggested edit requires **Apply** and the same task revision. |

## Exercise the current workflow

Use a synthetic meeting with a decision, a commitment, and one unrelated line. For example: “The release moves to Thursday. I’ll send the revised checklist tomorrow. The room is cold.” Run the [private Coach manual flow](../e2e/flows/private-meeting-coach.yaml) on `com.omi.omi-coach`, not a production Omi bundle. Prepare the speech model before evaluating offline capture.

1. Record and stop. Reopen the session after relaunch. Check that the decision and commitment are still in the transcript. A transcription failure must not appear as successful capture.
2. Find the commitment under **Review** and compare the quote with the transcript. Accept it and check that one task appears. The unrelated line must not become a task.
3. In **Chat**, ask what changed about the release. Check the cited transcript text, not just the answer. Ask for a task edit. Discard it and check that the task did not change. Request it again and apply it to verify the explicit write path.
4. Delete the synthetic session. The accepted task stays with **Source Removed**. The deleted transcript must no longer be retrievable from the store. Existing chat answers are separate records and are not a test of transcript retrieval.

If the model misses the commitment or cites an irrelevant turn, record the failure. A valid citation ID proves the source was retrieved, not that it supports the answer.

## Pick the next gap to close

1. **Custom local model first.** Coach still defaults to Apple Foundation Models. Validate one explicitly selected loopback model against the same workflow before adding vendors or changing the agent loop. Start with synthetic input. Require structured output for cards, commitments, and chat steps; an incompatible model or unavailable server must not send the request elsewhere. See the [provider seams and limitations](omi-coach-custom-ai-providers.md#4-provider-extension-points).
2. **One saved recap per meeting.** Re-run the synthetic meeting when evaluating a recap change. A passing result shows the decision in one readable recap with a resolvable transcript reference. A failed generation leaves the transcript and review queue usable. Do not introduce a second transcript, vector store, or task writer to close this gap.
3. **Make local citations useful before adding more memory.** Coach chat currently renders a citation label and text. Evaluate whether a user can locate the exact turn in the recorded session. A removed source must read as removed rather than resolve against a different turn. For the interaction, use the [desktop UX contract](ux-contract.md).

Keep remote providers in the explicit **Share** workflow unless the product separately authorizes a different data boundary. Continuous transcription sends raw audio, not just text. A loopback server can also forward prompts on its own; use a runtime that you control. Never call a remote or forwarding endpoint “on-device.”

## Verification

From the repository root, run the Coach tests and the existing loopback adapter tests:

```sh
xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests|LocalServerInferenceAdapterTests'
```

The [`PrivateCoach*Tests` suites](../Desktop/Tests/PrivateCoachTests.swift) cover local behavior using scripted replies. [`LocalServerInferenceAdapterTests`](../Desktop/Tests/LocalServerInferenceAdapterTests.swift) covers the transport contract, not a Coach-to-provider integration. Neither substitutes for the manual flow or establishes model quality.

**verify:** `grep -En 'PrivateCoachApp\.main|OMIApp\.main' desktop/macos/Desktop/Sources/Startup/OmiEntryPoint.swift` checks that the two workflows still start through separate app entry points.
