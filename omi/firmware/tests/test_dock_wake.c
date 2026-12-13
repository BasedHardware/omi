#include <assert.h>
#include <stdio.h>

#define OMI_DOCK_WAKE_HOST 1
#include "../omi/src/dock_wake.c"

static void test_classify_pure_vin_wakes(void)
{
    struct dock_wake_capture cap = {
        .reset_reason = NRF_RESET_RESETREAS_OFF_MASK,
        .button_latched = false,
        .vin_latched = true,
        .prev_vin_arm = DOCK_WAKE_ARM_HIGH,
        .has_pending_recovery = false,
    };
    assert(dock_wake_classify(&cap) == DOCK_WAKE_ACTION_SHOW_ACK);

    cap.prev_vin_arm = DOCK_WAKE_ARM_LOW;
    assert(dock_wake_classify(&cap) == DOCK_WAKE_ACTION_SILENT_REARM);

    cap.prev_vin_arm = DOCK_WAKE_ARM_NONE;
    assert(dock_wake_classify(&cap) == DOCK_WAKE_ACTION_NORMAL_BOOT);
}

static void test_classify_button_and_ambiguous_fallback(void)
{
    struct dock_wake_capture cap = {
        .reset_reason = NRF_RESET_RESETREAS_OFF_MASK,
        .button_latched = true,
        .vin_latched = false,
        .prev_vin_arm = DOCK_WAKE_ARM_HIGH,
        .has_pending_recovery = false,
    };
    assert(dock_wake_classify(&cap) == DOCK_WAKE_ACTION_NORMAL_BOOT);

    /* Simultaneous button + VIN: button always wins. */
    cap.vin_latched = true;
    assert(dock_wake_classify(&cap) == DOCK_WAKE_ACTION_NORMAL_BOOT);

    /* Lost latches (neither latched): safe fallback to normal boot. */
    cap.button_latched = false;
    cap.vin_latched = false;
    assert(dock_wake_classify(&cap) == DOCK_WAKE_ACTION_NORMAL_BOOT);

    /* Pending recovery / DFU / fatal latch: normal arbitration wins. */
    cap.vin_latched = true;
    cap.has_pending_recovery = true;
    assert(dock_wake_classify(&cap) == DOCK_WAKE_ACTION_NORMAL_BOOT);
}

static void test_classify_non_off_and_mixed_resets(void)
{
    const uint32_t non_pure[] = {
        0u,
        NRF_RESET_RESETREAS_RESETPIN_MASK,
        NRF_RESET_RESETREAS_DOG0_MASK,
        NRF_RESET_RESETREAS_DOG1_MASK,
        NRF_RESET_RESETREAS_SREQ_MASK,
        NRF_RESET_RESETREAS_LOCKUP_MASK,
        NRF_RESET_RESETREAS_OFF_MASK | NRF_RESET_RESETREAS_RESETPIN_MASK,
        NRF_RESET_RESETREAS_OFF_MASK | NRF_RESET_RESETREAS_DOG0_MASK,
        NRF_RESET_RESETREAS_OFF_MASK | NRF_RESET_RESETREAS_SREQ_MASK,
    };
    for (size_t i = 0; i < sizeof(non_pure) / sizeof(non_pure[0]); ++i) {
        struct dock_wake_capture cap = {
            .reset_reason = non_pure[i],
            .button_latched = false,
            .vin_latched = true,
            .prev_vin_arm = DOCK_WAKE_ARM_HIGH,
            .has_pending_recovery = false,
        };
        assert(dock_wake_classify(&cap) == DOCK_WAKE_ACTION_NORMAL_BOOT);
    }
    assert(dock_wake_classify(NULL) == DOCK_WAKE_ACTION_NORMAL_BOOT);
}

static void test_next_arm_selection(void)
{
    /* Normal off-dock shutdown arms HIGH for next insertion. */
    assert(dock_wake_next_arm(false, true, false) == DOCK_WAKE_ARM_HIGH);
    /* Normal on-dock shutdown arms LOW for silent undock re-arm. */
    assert(dock_wake_next_arm(false, true, true) == DOCK_WAKE_ARM_LOW);
    /* Jammed button disables VIN arm regardless of VIN level. */
    assert(dock_wake_next_arm(true, true, false) == DOCK_WAKE_ARM_NONE);
    assert(dock_wake_next_arm(true, true, true) == DOCK_WAKE_ARM_NONE);
    /* Unstable or failed VIN read degrades to button-only wake. */
    assert(dock_wake_next_arm(false, false, false) == DOCK_WAKE_ARM_NONE);
    assert(dock_wake_next_arm(false, false, true) == DOCK_WAKE_ARM_NONE);
}

int main(void)
{
    test_classify_pure_vin_wakes();
    test_classify_button_and_ambiguous_fallback();
    test_classify_non_off_and_mixed_resets();
    test_next_arm_selection();
    puts("dock wake: classification, button priority, reset gating and arm selection passed");
    return 0;
}
