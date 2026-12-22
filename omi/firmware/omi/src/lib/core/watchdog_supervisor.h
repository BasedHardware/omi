#ifndef OMI_WATCHDOG_SUPERVISOR_H
#define OMI_WATCHDOG_SUPERVISOR_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Explicit multi-subsystem watchdog supervisor.
 *
 * main() only feeds hardware WDT0 when every registered worker subsystem has
 * reported a heartbeat within its deadline. If any worker (system workqueue,
 * audio pusher, storage sync, SD worker) deadlocks, main() stops feeding WDT0
 * so the SoC recovers via hardware reset (and safe_mode catches crash loops).
 */

enum omi_wdog_subsys {
    OMI_WDOG_SUBSYS_SYSWORKQ = 0,
    OMI_WDOG_SUBSYS_PUSHER = 1,
    OMI_WDOG_SUBSYS_STORAGE = 2,
    OMI_WDOG_SUBSYS_SD_WORKER = 3,
    OMI_WDOG_SUBSYS_COUNT = 4,
};

enum omi_wdog_slot_state {
    OMI_WDOG_SLOT_UNREGISTERED = 0,
    OMI_WDOG_SLOT_ACTIVE = 1,
    OMI_WDOG_SLOT_PAUSED = 2,
    OMI_WDOG_SLOT_EXPIRED = 3,
};

struct omi_wdog_slot {
    enum omi_wdog_slot_state state;
    uint32_t timeout_ms;
    int64_t last_beat_ms;
};

struct omi_wdog_supervisor {
    struct omi_wdog_slot slots[OMI_WDOG_SUBSYS_COUNT];
    bool bypassed_for_shutdown;
};

void omi_wdog_sup_init(struct omi_wdog_supervisor *sup);
void omi_wdog_sup_register(struct omi_wdog_supervisor *sup,
                           enum omi_wdog_subsys id,
                           uint32_t timeout_ms,
                           int64_t now_ms);
void omi_wdog_sup_beat(struct omi_wdog_supervisor *sup, enum omi_wdog_subsys id, int64_t now_ms);
void omi_wdog_sup_pause(struct omi_wdog_supervisor *sup, enum omi_wdog_subsys id);
void omi_wdog_sup_resume(struct omi_wdog_supervisor *sup, enum omi_wdog_subsys id, int64_t now_ms);
void omi_wdog_sup_set_shutdown_bypass(struct omi_wdog_supervisor *sup, bool bypass);

/*
 * Returns true if WDT0 should be fed at now_ms. If false and failed_out is
 * non-NULL, *failed_out receives the first expired subsystem id.
 */
bool omi_wdog_sup_check(struct omi_wdog_supervisor *sup, int64_t now_ms, enum omi_wdog_subsys *failed_out);

#ifdef __cplusplus
}
#endif

#endif /* OMI_WATCHDOG_SUPERVISOR_H */
