#ifndef OMI_MIC_AAD_FSM_H
#define OMI_MIC_AAD_FSM_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Explicit state machine for microphone capture and T5838 hardware AAD sleep.
 *
 * Replaces scattered mic_running / aad_in_sleep / aad_req_sleep / aad_woke
 * flags and prevents:
 *  - Re-entering AAD sleep during an active shutdown (mic_off vs aad_thread race).
 *  - Rapid sleep/wake storms when WAKE stays asserted or low gain trips SW VAD.
 *  - Leaving the mic permanently wedged when dmic_trigger(START) fails on wake.
 */

enum omi_mic_state {
    OMI_MIC_OFF = 0,
    OMI_MIC_ACTIVE = 1,
    OMI_MIC_ENTERING_AAD = 2,
    OMI_MIC_AAD_SLEEP = 3,
    OMI_MIC_WAKING = 4,
    OMI_MIC_STOPPING = 5,
};

struct omi_mic_aad_fsm {
    enum omi_mic_state state;
    uint32_t base_hold_ms;
    uint32_t max_hold_ms;
    uint32_t current_hold_ms;
    int64_t last_voice_ms;
    uint8_t immediate_wake_streak;
    uint8_t false_wake_limit;     /* 0 = never give up on hardware AAD */
    uint32_t false_wake_retry_ms; /* how long AAD stays off after the limit */
    int64_t aad_off_until_ms;     /* no AAD sleep before this uptime */
};

void omi_mic_aad_fsm_init(struct omi_mic_aad_fsm *fsm,
                          uint32_t base_hold_ms,
                          uint32_t max_hold_ms,
                          uint8_t false_wake_limit,
                          uint32_t false_wake_retry_ms,
                          int64_t now_ms);

bool omi_mic_aad_on_started(struct omi_mic_aad_fsm *fsm, int64_t now_ms);

/*
 * Record a silence/voice decision window. Returns true if the hold interval
 * elapsed and the mic should request AAD sleep.
 */
bool omi_mic_aad_on_audio_window(struct omi_mic_aad_fsm *fsm, bool voice_detected, bool sync_active, int64_t now_ms);

/* Begin entering AAD sleep (only allowed from ACTIVE). */
bool omi_mic_aad_begin_sleep(struct omi_mic_aad_fsm *fsm, bool sync_active, int64_t now_ms);

/*
 * Complete AAD entry (ENTERING_AAD -> AAD_SLEEP). After false_wake_limit
 * entries in a row with WAKE already high and no voice in between, hardware
 * AAD is off for false_wake_retry_ms, then gets one more try (#27239).
 */
bool omi_mic_aad_finish_sleep(struct omi_mic_aad_fsm *fsm, bool wake_already_high, int64_t now_ms);

/* Begin waking from AAD sleep (AAD_SLEEP -> WAKING). */
bool omi_mic_aad_begin_wake(struct omi_mic_aad_fsm *fsm);

/*
 * Complete wake transition (WAKING -> ACTIVE on start_ok).
 * If start_ok is false, remains in WAKING so the caller can retry/recover
 * rather than falsely reporting ACTIVE or silently leaving the mic dead.
 */
bool omi_mic_aad_finish_wake(struct omi_mic_aad_fsm *fsm, bool start_ok, int64_t now_ms);

/* Enter STOPPING (blocks all sleep/wake transitions) then OFF. */
bool omi_mic_aad_begin_stop(struct omi_mic_aad_fsm *fsm);
void omi_mic_aad_finish_stop(struct omi_mic_aad_fsm *fsm);

bool omi_mic_aad_is_sleeping(const struct omi_mic_aad_fsm *fsm);
bool omi_mic_aad_is_active(const struct omi_mic_aad_fsm *fsm);

#ifdef __cplusplus
}
#endif

#endif /* OMI_MIC_AAD_FSM_H */
