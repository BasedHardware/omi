#include "watchdog_supervisor.h"

#include <stddef.h>
#include <string.h>

void omi_wdog_sup_init(struct omi_wdog_supervisor *sup)
{
    if (!sup) {
        return;
    }
    memset(sup, 0, sizeof(*sup));
}

void omi_wdog_sup_register(struct omi_wdog_supervisor *sup,
                           enum omi_wdog_subsys id,
                           uint32_t timeout_ms,
                           int64_t now_ms)
{
    if (!sup || id < 0 || id >= OMI_WDOG_SUBSYS_COUNT || timeout_ms == 0U) {
        return;
    }
    sup->slots[id].state = OMI_WDOG_SLOT_ACTIVE;
    sup->slots[id].timeout_ms = timeout_ms;
    sup->slots[id].last_beat_ms = now_ms;
}

void omi_wdog_sup_beat(struct omi_wdog_supervisor *sup, enum omi_wdog_subsys id, int64_t now_ms)
{
    if (!sup || id < 0 || id >= OMI_WDOG_SUBSYS_COUNT) {
        return;
    }
    if (sup->slots[id].state == OMI_WDOG_SLOT_ACTIVE || sup->slots[id].state == OMI_WDOG_SLOT_EXPIRED) {
        sup->slots[id].last_beat_ms = now_ms;
        sup->slots[id].state = OMI_WDOG_SLOT_ACTIVE;
    }
}

void omi_wdog_sup_pause(struct omi_wdog_supervisor *sup, enum omi_wdog_subsys id)
{
    if (!sup || id < 0 || id >= OMI_WDOG_SUBSYS_COUNT) {
        return;
    }
    if (sup->slots[id].state == OMI_WDOG_SLOT_ACTIVE || sup->slots[id].state == OMI_WDOG_SLOT_EXPIRED) {
        sup->slots[id].state = OMI_WDOG_SLOT_PAUSED;
    }
}

void omi_wdog_sup_resume(struct omi_wdog_supervisor *sup, enum omi_wdog_subsys id, int64_t now_ms)
{
    if (!sup || id < 0 || id >= OMI_WDOG_SUBSYS_COUNT) {
        return;
    }
    if (sup->slots[id].state == OMI_WDOG_SLOT_PAUSED) {
        sup->slots[id].last_beat_ms = now_ms;
        sup->slots[id].state = OMI_WDOG_SLOT_ACTIVE;
    }
}

void omi_wdog_sup_set_shutdown_bypass(struct omi_wdog_supervisor *sup, bool bypass)
{
    if (!sup) {
        return;
    }
    sup->bypassed_for_shutdown = bypass;
}

bool omi_wdog_sup_check(struct omi_wdog_supervisor *sup, int64_t now_ms, enum omi_wdog_subsys *failed_out)
{
    if (!sup) {
        return true;
    }
    if (sup->bypassed_for_shutdown) {
        return true;
    }
    for (int i = 0; i < OMI_WDOG_SUBSYS_COUNT; i++) {
        struct omi_wdog_slot *slot = &sup->slots[i];
        if (slot->state == OMI_WDOG_SLOT_ACTIVE) {
            if ((now_ms - slot->last_beat_ms) > (int64_t) slot->timeout_ms) {
                slot->state = OMI_WDOG_SLOT_EXPIRED;
                if (failed_out) {
                    *failed_out = (enum omi_wdog_subsys) i;
                }
                return false;
            }
        } else if (slot->state == OMI_WDOG_SLOT_EXPIRED) {
            if (failed_out) {
                *failed_out = (enum omi_wdog_subsys) i;
            }
            return false;
        }
    }
    return true;
}
