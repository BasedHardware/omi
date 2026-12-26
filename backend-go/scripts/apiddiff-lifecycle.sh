#!/bin/bash
# Unlike -run alone, require a passing result for every named contract.
set -euo pipefail
cases=(
    TestAllowancePoll TestParkedUploadReleasesOnlyOnChoice TestParkedUploadExpiresBeforeStagingLifecycle TestParkDeadlineFollowsAnOlderStagedObject
    TestLifecycleMixedTerminalUpload TestSessionSettlesPositiveVADWithoutRecoverableWords
    TestLifecycleSpeechWithoutText TestLifecycleSpeechRetentionWire
    TestAllowanceAdmissionOnHomeAndDetail TestLifecycleFolderKeep TestLifecycleOwnerViews
    TestF17DeadLetterClosesBindingPreservesSpeechAndWritesAttention
    TestLifecycleOnDemandAudio TestLifecycleIntroductoryAllowance TestLifecycleCustodyOwners
)
pattern=$(IFS='|'; echo "^(${cases[*]})$")
export TEST_FIRESTORE_REQUIRED=1
./scripts/with-postgres.sh ./scripts/with-firestore.sh "${GO:-go}" test -count=1 -v -run "$pattern" \
    ./internal/api/synchttp ./internal/adapters/sessionstore ./cmd/workerd \
    ./internal/adapters/conversationviews ./internal/adapters/finalizationdocs |
    python3 -c '
import sys

missing = set(sys.argv[1:])
for line in sys.stdin:
    print(line, end="")
    if line.startswith("--- PASS: "):
        missing.discard(line.split()[2])
if missing:
    sys.exit("Missing or skipped lifecycle contracts: " + ", ".join(sorted(missing)))
' "${cases[@]}"
