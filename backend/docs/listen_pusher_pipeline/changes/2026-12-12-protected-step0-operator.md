## Protected Go Batch Step 0 operator route

In **Deploy Backend to Cloud RUN**, dispatch from `main` with `environment=prod`,
`mode=go-batch-step0-handoff` and the Release requester label. The dispatcher
approves the `prod` environment under R15. Start a fresh dispatch for any retry.
Both directions use the production train lock and a single Cloud Run task in
`backend-sync-go-batch-step0`. The task uses the digest, runtime service account,
two versioned secret references and VPC settings of the revision receiving
100% of `backend-sync` traffic. It runs the reviewed script from the workflow
commit in that image.

Read the task's `engine=to_go epoch=<number>` receipt in Cloud Run execution
logs. Confirm the epoch advanced by one, then verify that the next protected
uploads increment `omi_go_batch_intake_total`. Post five clean unit receipts
on SCA-4373.

For rollback, dispatch the same workflow with `mode=go-batch-step0-handback`.
The task checks the same single-owner allowlist and Workerd readiness, parks
new admission at `to_python`, and requests the Workerd seal for that epoch.
The seal rejects stale Go appends and reports when acknowledged work has
drained. If the task reports incomplete, check Workerd and redispatch handback
after draining. Release can confirm completion from `engine=python epoch=<number>`
in the new execution log. Protected uploads do not use the external content
journal, so unexpected external receipts stop rollback at the custody fence.

The one-shot rollback adds one park transaction and one completion transaction
for this owner. The forward path uses the existing privacy and custody
transaction. There is no additional Firestore work per upload.
