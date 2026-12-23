# Closed capture marker writes disabled pending trusted execution

SCA-10706 closes direct CLI apply and rollback. The [offline protocol](../../runbooks/retain-closed-captures.md#writer-exclusion)
checks the same maintenance record in every marker batch. The emulator
exercises delayed commits and interrupted recovery. Production requires
separate access approval, enforcement and drain. Keep guards and indexes
in place. No change to audio, status or recording eligibility.
