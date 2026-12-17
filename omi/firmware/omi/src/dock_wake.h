#ifndef OMI_DOCK_WAKE_H
#define OMI_DOCK_WAKE_H

#include <stdbool.h>
#include <stdint.h>

/* Armed System OFF wake polarity for VIN_DETECT (P1.06). */
enum dock_wake_arm_mode {
    DOCK_WAKE_ARM_NONE = 0, /* button-only wake (jammed button or VIN fault) */
    DOCK_WAKE_ARM_HIGH = 1, /* armed to wake on dock insertion (VIN high) */
    DOCK_WAKE_ARM_LOW = 2,  /* armed to wake on dock removal (VIN low) */
};

/* Early-boot classification for a potential dock wake. */
enum dock_wake_action {
    DOCK_WAKE_ACTION_NORMAL_BOOT = 0,
    DOCK_WAKE_ACTION_SHOW_ACK = 1,     /* pure OFF wake, VIN-only, previously armed HIGH */
    DOCK_WAKE_ACTION_SILENT_REARM = 2, /* pure OFF wake, VIN-only, previously armed LOW */
};

/* Raw hardware/simulator wake evidence captured before Zephyr GPIO init. */
struct dock_wake_capture {
    uint32_t reset_reason;
    bool button_latched;
    bool vin_latched;
    enum dock_wake_arm_mode prev_vin_arm;
    bool has_pending_recovery;
};

/* Pure policy functions (host unit-testable without Zephyr/hardware). */
enum dock_wake_action dock_wake_classify(const struct dock_wake_capture *cap);
enum dock_wake_arm_mode dock_wake_next_arm(bool button_held, bool vin_valid, bool vin_high);

#ifndef OMI_DOCK_WAKE_HOST

/* Capture raw wake evidence before Zephyr GPIO init mutates latches/senses.
 * Returns true when this boot is positively classified as a VIN-only OFF wake
 * and safe_mode_early_boot() should defer mutating retained trial counters. */
bool dock_wake_early_capture(uint32_t reset_reason, bool has_pending_recovery);

/* Handle a classified dock wake at the top of main(), before safe_mode_restore(),
 * settings, normal haptic and deferred devices.
 *
 * Returns false if this boot should continue as a normal boot (either not a
 * dock wake, or promoted by a user button press — in which case deferred
 * safe_mode_early_boot() accounting has already been applied once).
 * Never returns if the dock wake completes and returns to System OFF. */
bool dock_wake_handle_boot(void);

/* Final atomic System OFF armer shared by normal shutdown (button.c),
 * SAFE shutdown (safe_mode.c) and dock-wake terminal return.
 *
 * Caller must have already removed any runtime button GPIO callback and waited
 * for button release (or timed out with button_still_held=true).
 *
 * Under irq_lock(), re-samples the button and VIN, disables obsolete senses,
 * clears owned latch bits, arms usr_btn and (when !button_still_held) VIN,
 * and enters sys_poweroff(). Returns negative errno only if arming usr_btn
 * fails (after unlocking IRQs) so the caller can fall back to error recovery. */
int dock_wake_enter_system_off(bool button_still_held);

#ifdef CONFIG_OMI_NATIVE_SIM
/* Simulator hooks implemented in sim_power.c. */
void omi_sim_dock_wake_capture(struct dock_wake_capture *out);
void omi_sim_dock_wake_record_arm(enum dock_wake_arm_mode vin_arm, bool button_wake_on_release);
void omi_sim_dock_wake_record_ack(uint8_t duty_pct, uint32_t duration_ms);
#endif

#endif /* OMI_DOCK_WAKE_HOST */

#endif /* OMI_DOCK_WAKE_H */
