# Pause two paths that can release audio before comparison

The [emergency pause](../entitlement-and-caps.md#paid-plan-release-of-parked-go-chunks)
defaults off. Use the apid canary env and workerd intake.pauseUncomparedHeld together.
Verify all serving replicas before relying on the pause. Monitor staging deadlines
separately. A user may need to tap Process again after resumption.

The signed-decision store test checks the held seconds and remaining minutes across
retries. The paid route test covers retry, dry run, resumption and receipt replay.
