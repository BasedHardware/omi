#include "mic_aad_fsm.h"

void omi_mic_aad_fsm_init(struct omi_mic_aad_fsm *fsm,
                          uint32_t base_hold_ms,
                          uint32_t max_hold_ms,
                          uint8_t false_wake_limit,
                          uint32_t false_wake_retry_ms,
                          int64_t now_ms)
{
    if (!fsm) {
        return;
    }
    uint32_t base = (base_hold_ms > 0U) ? base_hold_ms : 1000U;
    uint32_t max_h = (max_hold_ms >= base) ? max_hold_ms : base;
    fsm->state = OMI_MIC_OFF;
    fsm->base_hold_ms = base;
    fsm->max_hold_ms = max_h;
    fsm->current_hold_ms = base;
    fsm->last_voice_ms = now_ms;
    fsm->immediate_wake_streak = 0U;
    fsm->false_wake_limit = false_wake_limit;
    fsm->false_wake_retry_ms = false_wake_retry_ms;
    fsm->aad_off_until_ms = 0;
}

bool omi_mic_aad_on_started(struct omi_mic_aad_fsm *fsm, int64_t now_ms)
{
    if (!fsm || fsm->state != OMI_MIC_OFF) {
        return false;
    }
    fsm->state = OMI_MIC_ACTIVE;
    fsm->last_voice_ms = now_ms;
    fsm->current_hold_ms = fsm->base_hold_ms;
    fsm->immediate_wake_streak = 0U;
    return true;
}

bool omi_mic_aad_on_audio_window(struct omi_mic_aad_fsm *fsm, bool voice_detected, bool sync_active, int64_t now_ms)
{
    if (!fsm || fsm->state != OMI_MIC_ACTIVE) {
        return false;
    }
    if (voice_detected) {
        fsm->last_voice_ms = now_ms;
        fsm->immediate_wake_streak = 0U;
        fsm->current_hold_ms = fsm->base_hold_ms;
        return false;
    }
    if (sync_active || now_ms < fsm->aad_off_until_ms) {
        return false;
    }
    return (now_ms - fsm->last_voice_ms) >= (int64_t) fsm->current_hold_ms;
}

bool omi_mic_aad_begin_sleep(struct omi_mic_aad_fsm *fsm, bool sync_active, int64_t now_ms)
{
    if (!fsm || fsm->state != OMI_MIC_ACTIVE || sync_active || now_ms < fsm->aad_off_until_ms) {
        return false;
    }
    if ((now_ms - fsm->last_voice_ms) < (int64_t) fsm->current_hold_ms) {
        return false;
    }
    fsm->state = OMI_MIC_ENTERING_AAD;
    return true;
}

bool omi_mic_aad_finish_sleep(struct omi_mic_aad_fsm *fsm, bool wake_already_high, int64_t now_ms)
{
    if (!fsm || fsm->state != OMI_MIC_ENTERING_AAD) {
        return false;
    }
    fsm->state = OMI_MIC_AAD_SLEEP;
    if (wake_already_high) {
        if (fsm->immediate_wake_streak < UINT8_MAX) {
            fsm->immediate_wake_streak++;
        }
        if (fsm->false_wake_limit && fsm->immediate_wake_streak >= fsm->false_wake_limit) {
            fsm->aad_off_until_ms = now_ms + (int64_t) fsm->false_wake_retry_ms;
        }
        uint32_t doubled =
            (fsm->current_hold_ms > fsm->max_hold_ms / 2U) ? fsm->max_hold_ms : (fsm->current_hold_ms * 2U);
        fsm->current_hold_ms = doubled;
    } else {
        fsm->immediate_wake_streak = 0U;
        fsm->current_hold_ms = fsm->base_hold_ms;
    }
    return true;
}

bool omi_mic_aad_begin_wake(struct omi_mic_aad_fsm *fsm)
{
    if (!fsm || fsm->state != OMI_MIC_AAD_SLEEP) {
        return false;
    }
    fsm->state = OMI_MIC_WAKING;
    return true;
}

bool omi_mic_aad_finish_wake(struct omi_mic_aad_fsm *fsm, bool start_ok, int64_t now_ms)
{
    if (!fsm || fsm->state != OMI_MIC_WAKING) {
        return false;
    }
    if (!start_ok) {
        return false;
    }
    fsm->state = OMI_MIC_ACTIVE;
    fsm->last_voice_ms = now_ms;
    return true;
}

bool omi_mic_aad_begin_stop(struct omi_mic_aad_fsm *fsm)
{
    if (!fsm || fsm->state == OMI_MIC_OFF || fsm->state == OMI_MIC_STOPPING) {
        return false;
    }
    fsm->state = OMI_MIC_STOPPING;
    return true;
}

void omi_mic_aad_finish_stop(struct omi_mic_aad_fsm *fsm)
{
    if (!fsm) {
        return;
    }
    fsm->state = OMI_MIC_OFF;
}

bool omi_mic_aad_is_sleeping(const struct omi_mic_aad_fsm *fsm)
{
    return fsm && fsm->state == OMI_MIC_AAD_SLEEP;
}

bool omi_mic_aad_is_active(const struct omi_mic_aad_fsm *fsm)
{
    return fsm && fsm->state == OMI_MIC_ACTIVE;
}
