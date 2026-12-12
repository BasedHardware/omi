#ifndef OMI_SD_POWER_FSM_H
#define OMI_SD_POWER_FSM_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Explicit state machine governing SD NAND power, mount, idle sleep, and
 * shutdown. Coordinates BLE link state and mic AAD sleep in one place so:
 *  - BLE connect vs AAD sleep never races into powering SD off while connected.
 *  - BLE disconnect while mic is already in AAD sleep reliably powers SD off.
 *  - Shutdown is a sticky terminal state: no backoff retry or wake can re-power
 *    the SD rail once shutdown starts.
 */

enum omi_sd_power_state {
    OMI_SD_BOOTING = 0,
    OMI_SD_MOUNTED = 1,
    OMI_SD_IDLE_OFF = 2,
    OMI_SD_REMOUNTING = 3,
    OMI_SD_BLOCKED = 4,
    OMI_SD_SHUTDOWN = 5,
};

enum omi_sd_power_action {
    OMI_SD_ACT_NONE = 0,
    OMI_SD_ACT_POWER_ON = 1,
    OMI_SD_ACT_POWER_OFF = 2,
};

struct omi_sd_power_fsm {
    enum omi_sd_power_state state;
    bool ble_connected;
    bool mic_sleeping;
};

void omi_sd_power_fsm_init(struct omi_sd_power_fsm *fsm);

/*
 * Evaluate whether SD should be powered off right now given current policy
 * inputs. Never powers off while BLE is connected, mic is active, or audio
 * writes remain pending.
 */
bool omi_sd_power_should_sleep(const struct omi_sd_power_fsm *fsm, bool has_pending_writes);

/* Update policy inputs; returns whether the caller should enqueue POWER_ON or POWER_OFF. */
enum omi_sd_power_action omi_sd_power_on_ble_changed(struct omi_sd_power_fsm *fsm, bool connected);
enum omi_sd_power_action omi_sd_power_on_mic_sleep_changed(struct omi_sd_power_fsm *fsm, bool sleeping);

/* Worker-side transitions once hardware operations complete. */
/*
 * Complete a mount. Returns OMI_SD_ACT_POWER_OFF if neither BLE nor active mic
 * needs the card anymore (e.g., mic entered AAD sleep during boot mount).
 */
enum omi_sd_power_action omi_sd_power_on_mount_ok(struct omi_sd_power_fsm *fsm);
void omi_sd_power_on_mount_failed(struct omi_sd_power_fsm *fsm);
/*
 * Complete an idle power-off. Returns OMI_SD_ACT_POWER_ON (and transitions
 * to REMOUNTING) if BLE connected or mic woke while sd_unmount() was running.
 */
enum omi_sd_power_action omi_sd_power_on_idle_off_done(struct omi_sd_power_fsm *fsm);
void omi_sd_power_on_write_blocked(struct omi_sd_power_fsm *fsm);
void omi_sd_power_on_shutdown(struct omi_sd_power_fsm *fsm);

/* True when the card is allowed to mount/remount. */
bool omi_sd_power_can_mount(const struct omi_sd_power_fsm *fsm);

/* True when current policy wants the card mounted (BLE connected or mic active). */
bool omi_sd_power_wants_on(const struct omi_sd_power_fsm *fsm);

/* True when an incoming write should be accepted (mounted or waking up). */
bool omi_sd_power_accepts_writes(const struct omi_sd_power_fsm *fsm);

#ifdef __cplusplus
}
#endif

#endif /* OMI_SD_POWER_FSM_H */
