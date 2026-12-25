#ifndef BUTTON_GESTURE_H
#define BUTTON_GESTURE_H

#include <stdbool.h>
#include <stdint.h>

#include "button_fsm.h"

/* Bond-clear arm on top of the button state machine (button_fsm.h), kept free
 * of Zephyr so tests/test_button_gesture.c can run it on the host.
 *
 * Only a completed double tap arms the bond clear, and only the press that
 * follows it can use the arm. That press consumes the arm when it starts: if
 * it started within BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS of the double tap and
 * is held into a long press, it clears the bond instead of powering off; if it
 * started later, or is released early, the arm is gone. */

#define BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS 5000

typedef struct {
    bool was_pressed;
    /* When the current or last press was first seen. */
    int64_t press_uptime_ms;
    /* A completed double tap armed the bond clear and no press has started since. */
    bool armed;
    int64_t arm_uptime_ms;
    /* The current press started inside the arm window: a long press clears. */
    bool press;
} button_unpair_arm_t;

/*
 * Call once per poll tick, after omi_button_fsm_step(), with the same sampled
 * level, the event that step returned and the same monotonic time.
 *
 * Returns true only with OMI_BTN_EV_LONG_PRESS, when that long press must
 * clear the BLE bond instead of powering off.
 */
static inline bool
button_unpair_step(button_unpair_arm_t *s, bool pressed, enum omi_button_fsm_event ev, int64_t now_ms)
{
    bool clear = false;

    if (pressed && !s->was_pressed) {
        s->press_uptime_ms = now_ms;
        /* Expire the arm against uptime before this press can use it, then
         * consume it: no later press may clear the bond. */
        s->press = s->armed && (now_ms - s->arm_uptime_ms) <= BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS;
        s->armed = false;
    }
    if (s->armed && (now_ms - s->arm_uptime_ms) > BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS) {
        s->armed = false;
    }

    switch (ev) {
    case OMI_BTN_EV_SINGLE_TAP:
        s->armed = false;
        break;
    case OMI_BTN_EV_DOUBLE_TAP:
        s->armed = true;
        s->arm_uptime_ms = now_ms;
        s->press = false;
        break;
    case OMI_BTN_EV_LONG_PRESS:
        clear = s->press;
        s->press = false;
        break;
    default:
        break;
    }

    /* A press released before the long press threshold used up its arm. */
    if (!pressed) {
        s->press = false;
    }
    s->was_pressed = pressed;
    return clear;
}

#endif // BUTTON_GESTURE_H
