#include "button_fsm.h"

void omi_button_fsm_init(struct omi_button_fsm *fsm, struct omi_button_fsm_config cfg)
{
    if (!fsm) {
        return;
    }
    fsm->state = OMI_BTN_IDLE;
    fsm->cfg = cfg;
    fsm->state_entered_ms = 0;
}

void omi_button_fsm_ignore_until_release(struct omi_button_fsm *fsm)
{
    if (!fsm) {
        return;
    }
    fsm->state = OMI_BTN_WAIT_RELEASE;
}

enum omi_button_fsm_event omi_button_fsm_step(struct omi_button_fsm *fsm, bool pressed, int64_t now_ms)
{
    if (!fsm) {
        return OMI_BTN_EV_NONE;
    }

    int64_t elapsed = now_ms - fsm->state_entered_ms;

    switch (fsm->state) {
    case OMI_BTN_IDLE:
        if (pressed) {
            fsm->state = OMI_BTN_PRESSED_FIRST;
            fsm->state_entered_ms = now_ms;
        }
        return OMI_BTN_EV_NONE;

    case OMI_BTN_PRESSED_FIRST:
        if (!pressed) {
            if (elapsed < (int64_t) fsm->cfg.tap_max_ms) {
                fsm->state = OMI_BTN_WAIT_SECOND_TAP;
                fsm->state_entered_ms = now_ms;
                return OMI_BTN_EV_NONE;
            }
            fsm->state = OMI_BTN_IDLE;
            fsm->state_entered_ms = now_ms;
            return OMI_BTN_EV_RELEASE;
        }
        if (elapsed >= (int64_t) fsm->cfg.long_press_ms) {
            fsm->state = OMI_BTN_LONG_HELD;
            fsm->state_entered_ms = now_ms;
            return OMI_BTN_EV_LONG_PRESS;
        }
        return OMI_BTN_EV_NONE;

    case OMI_BTN_WAIT_SECOND_TAP:
        /* Check expiry BEFORE accepting a new press so a delayed workqueue poll
         * never turns a late press (> double_tap_window_ms) into DOUBLE_TAP. */
        if (elapsed >= (int64_t) fsm->cfg.double_tap_window_ms) {
            fsm->state = pressed ? OMI_BTN_PRESSED_FIRST : OMI_BTN_IDLE;
            fsm->state_entered_ms = now_ms;
            return OMI_BTN_EV_SINGLE_TAP;
        }
        if (pressed) {
            fsm->state = OMI_BTN_PRESSED_SECOND;
            fsm->state_entered_ms = now_ms;
            return OMI_BTN_EV_NONE;
        }
        return OMI_BTN_EV_NONE;

    case OMI_BTN_PRESSED_SECOND:
        if (!pressed) {
            fsm->state = OMI_BTN_IDLE;
            fsm->state_entered_ms = now_ms;
            if (elapsed < (int64_t) fsm->cfg.tap_max_ms) {
                return OMI_BTN_EV_DOUBLE_TAP;
            }
            return OMI_BTN_EV_RELEASE;
        }
        if (elapsed >= (int64_t) fsm->cfg.long_press_ms) {
            fsm->state = OMI_BTN_LONG_HELD;
            fsm->state_entered_ms = now_ms;
            return OMI_BTN_EV_LONG_PRESS;
        }
        return OMI_BTN_EV_NONE;

    case OMI_BTN_LONG_HELD:
        if (!pressed) {
            fsm->state = OMI_BTN_IDLE;
            fsm->state_entered_ms = now_ms;
            return OMI_BTN_EV_RELEASE;
        }
        return OMI_BTN_EV_NONE;

    case OMI_BTN_WAIT_RELEASE:
        if (!pressed) {
            fsm->state = OMI_BTN_IDLE;
            fsm->state_entered_ms = now_ms;
        }
        return OMI_BTN_EV_NONE;
    }

    fsm->state = OMI_BTN_IDLE;
    return OMI_BTN_EV_NONE;
}
