#ifndef OMI_BUTTON_FSM_H
#define OMI_BUTTON_FSM_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Explicit button gesture state machine.
 *
 * Replaces the ad-hoc counter/timestamp logic in button.c where:
 *  - The 600 ms double-tap window was cut off at 300 ms by the single-tap check.
 *  - Every single/double tap emitted a spurious RELEASE event one tick later.
 */

enum omi_button_fsm_state {
    OMI_BTN_IDLE = 0,
    OMI_BTN_PRESSED_FIRST = 1,
    OMI_BTN_WAIT_SECOND_TAP = 2,
    OMI_BTN_PRESSED_SECOND = 3,
    OMI_BTN_LONG_HELD = 4,
    /* A press already under way when sampling began (e.g. the power-on or
     * wake press): ignored, with no event, until its first release. */
    OMI_BTN_WAIT_RELEASE = 5,
};

enum omi_button_fsm_event {
    OMI_BTN_EV_NONE = 0,
    OMI_BTN_EV_SINGLE_TAP = 1,
    OMI_BTN_EV_DOUBLE_TAP = 2,
    OMI_BTN_EV_LONG_PRESS = 3,
    OMI_BTN_EV_RELEASE = 4,
};

struct omi_button_fsm_config {
    uint32_t tap_max_ms;
    uint32_t double_tap_window_ms;
    uint32_t long_press_ms;
};

struct omi_button_fsm {
    enum omi_button_fsm_state state;
    struct omi_button_fsm_config cfg;
    int64_t state_entered_ms;
};

void omi_button_fsm_init(struct omi_button_fsm *fsm, struct omi_button_fsm_config cfg);

/* Ignore the current press until it is released. Call after init when the
 * button already reads pressed, so a press held across boot never becomes a
 * gesture (a 3 s boot hold must not power the pendant straight back off). */
void omi_button_fsm_ignore_until_release(struct omi_button_fsm *fsm);

/* Advance the state machine on a sampled button level at monotonic time now_ms. */
enum omi_button_fsm_event omi_button_fsm_step(struct omi_button_fsm *fsm, bool pressed, int64_t now_ms);

#ifdef __cplusplus
}
#endif

#endif /* OMI_BUTTON_FSM_H */
