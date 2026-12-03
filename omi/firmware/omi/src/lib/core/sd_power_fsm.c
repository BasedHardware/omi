#include "sd_power_fsm.h"

void omi_sd_power_fsm_init(struct omi_sd_power_fsm *fsm)
{
    if (!fsm) {
        return;
    }
    fsm->state = OMI_SD_BOOTING;
    fsm->ble_connected = false;
    fsm->mic_sleeping = false;
}

bool omi_sd_power_should_sleep(const struct omi_sd_power_fsm *fsm, bool has_pending_writes)
{
    if (!fsm) {
        return false;
    }
    if (fsm->state != OMI_SD_MOUNTED) {
        return false;
    }
    return !fsm->ble_connected && fsm->mic_sleeping && !has_pending_writes;
}

static enum omi_sd_power_action reconcile_power(struct omi_sd_power_fsm *fsm)
{
    if (fsm->state == OMI_SD_SHUTDOWN || fsm->state == OMI_SD_BLOCKED || fsm->state == OMI_SD_BOOTING) {
        return OMI_SD_ACT_NONE;
    }

    bool want_on = fsm->ble_connected || !fsm->mic_sleeping;
    if (want_on) {
        if (fsm->state == OMI_SD_IDLE_OFF) {
            fsm->state = OMI_SD_REMOUNTING;
            return OMI_SD_ACT_POWER_ON;
        }
        return OMI_SD_ACT_NONE;
    }

    /* Neither BLE nor active mic needs the card. */
    if (fsm->state == OMI_SD_MOUNTED || fsm->state == OMI_SD_REMOUNTING) {
        return OMI_SD_ACT_POWER_OFF;
    }
    return OMI_SD_ACT_NONE;
}

enum omi_sd_power_action omi_sd_power_on_ble_changed(struct omi_sd_power_fsm *fsm, bool connected)
{
    if (!fsm) {
        return OMI_SD_ACT_NONE;
    }
    fsm->ble_connected = connected;
    return reconcile_power(fsm);
}

enum omi_sd_power_action omi_sd_power_on_mic_sleep_changed(struct omi_sd_power_fsm *fsm, bool sleeping)
{
    if (!fsm) {
        return OMI_SD_ACT_NONE;
    }
    fsm->mic_sleeping = sleeping;
    return reconcile_power(fsm);
}

enum omi_sd_power_action omi_sd_power_on_mount_ok(struct omi_sd_power_fsm *fsm)
{
    if (!fsm || fsm->state == OMI_SD_SHUTDOWN || fsm->state == OMI_SD_BLOCKED) {
        return OMI_SD_ACT_NONE;
    }
    fsm->state = OMI_SD_MOUNTED;
    return reconcile_power(fsm);
}

void omi_sd_power_on_mount_failed(struct omi_sd_power_fsm *fsm)
{
    if (!fsm) {
        return;
    }
    /* Return failed remounts to IDLE_OFF so future reconnects, wakes, or
     * periodic worker retries can mount again instead of stranding. */
    if (fsm->state == OMI_SD_REMOUNTING) {
        fsm->state = OMI_SD_IDLE_OFF;
    }
}

enum omi_sd_power_action omi_sd_power_on_idle_off_done(struct omi_sd_power_fsm *fsm)
{
    if (!fsm || fsm->state == OMI_SD_SHUTDOWN || fsm->state == OMI_SD_BLOCKED) {
        return OMI_SD_ACT_NONE;
    }
    fsm->state = OMI_SD_IDLE_OFF;
    return reconcile_power(fsm);
}

void omi_sd_power_on_write_blocked(struct omi_sd_power_fsm *fsm)
{
    if (!fsm || fsm->state == OMI_SD_SHUTDOWN) {
        return;
    }
    fsm->state = OMI_SD_BLOCKED;
}

void omi_sd_power_on_shutdown(struct omi_sd_power_fsm *fsm)
{
    if (!fsm) {
        return;
    }
    fsm->state = OMI_SD_SHUTDOWN;
}

bool omi_sd_power_can_mount(const struct omi_sd_power_fsm *fsm)
{
    if (!fsm) {
        return false;
    }
    return fsm->state != OMI_SD_SHUTDOWN && fsm->state != OMI_SD_BLOCKED;
}

bool omi_sd_power_wants_on(const struct omi_sd_power_fsm *fsm)
{
    if (!fsm || fsm->state == OMI_SD_SHUTDOWN || fsm->state == OMI_SD_BLOCKED) {
        return false;
    }
    return fsm->ble_connected || !fsm->mic_sleeping;
}

bool omi_sd_power_accepts_writes(const struct omi_sd_power_fsm *fsm)
{
    if (!fsm) {
        return false;
    }
    return fsm->state == OMI_SD_MOUNTED || fsm->state == OMI_SD_REMOUNTING ||
           (fsm->state == OMI_SD_IDLE_OFF && omi_sd_power_wants_on(fsm));
}
