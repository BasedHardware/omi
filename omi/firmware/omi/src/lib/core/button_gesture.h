#ifndef BUTTON_GESTURE_H
#define BUTTON_GESTURE_H

#include <stdbool.h>
#include <stdint.h>

/* Button gesture state machine, kept free of Zephyr so tests/test_button_gesture.c
 * can run it on the host. Tap and long-press timing are counted in poll ticks,
 * exactly as check_button_level() did before this was extracted. */

#define BUTTON_GESTURE_TAP_THRESHOLD_MS 300     // 300 ms for single tap
#define BUTTON_GESTURE_DOUBLE_TAP_WINDOW_MS 600 // 600 ms maximum for double-tap
#define BUTTON_GESTURE_LONG_PRESS_MS 3000       // 3000 ms for long press (power off)
#define BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS 5000
/* A third tap released within this time of the double tap is a triple tap. */
#define BUTTON_GESTURE_TRIPLE_TAP_WINDOW_MS 600

typedef enum {
    BUTTON_GESTURE_NONE = 0,
    BUTTON_GESTURE_SINGLE_TAP,
    BUTTON_GESTURE_DOUBLE_TAP,
    BUTTON_GESTURE_TRIPLE_TAP,
    BUTTON_GESTURE_LONG_PRESS,
    BUTTON_GESTURE_RELEASE,
} button_gesture_event_t;

typedef struct {
    uint32_t tick_interval_ms;
    uint32_t current_time;
    uint32_t press_start_time;
    uint32_t release_time;
    uint32_t last_tap_time;
    bool is_pressed;
    int64_t press_uptime_ms;
    /* A completed double-tap armed the bond clear and no press has started since. */
    bool unpair_armed;
    int64_t unpair_arm_uptime_ms;
    /* The current press started inside the arm window: a long press clears. */
    bool unpair_press;
    /* A completed double tap may become a triple tap (add device). Measured
     * on uptime, because the tick counter resets on the release event. */
    bool triple_armed;
    int64_t triple_arm_uptime_ms;
    button_gesture_event_t last_event;
} button_gesture_state_t;

typedef struct {
    button_gesture_event_t event;
    /* First tick of this event (long press and release repeat while they last). */
    bool one_shot;
    /* One-shot long press: clear the BLE bond instead of powering off. */
    bool clear_bonds;
    /* One-shot long press: power off. */
    bool power_off;
    /* One-shot triple tap: open the add-device pairing window. */
    bool add_device;
} button_gesture_result_t;

static inline void button_gesture_init(button_gesture_state_t *s, uint32_t tick_interval_ms)
{
    const button_gesture_state_t zeroed = {0};
    *s = zeroed;
    s->tick_interval_ms = tick_interval_ms;
}

/*
 * Advances the gesture state machine by one poll tick.
 *
 * Only a completed double-tap arms the bond clear, and only the press that
 * follows it can use the arm. That press consumes the arm when it starts: if
 * it started within BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS of the double tap and
 * is held into a long press, it clears the bond instead of powering off; if it
 * started later, or is released early, the arm is gone. `uptime_ms` is
 * wall-clock milliseconds and is used only for that window, because the tick
 * counter resets on every release and cannot measure a span across releases.
 */
static inline button_gesture_result_t button_gesture_step(button_gesture_state_t *s, bool pressed, int64_t uptime_ms)
{
    button_gesture_result_t result = {BUTTON_GESTURE_NONE, false, false, false, false};
    const uint32_t interval = s->tick_interval_ms;

    s->current_time = s->current_time + 1;

    button_gesture_event_t event = BUTTON_GESTURE_NONE;

    // Debouncing pressed state
    if (pressed && !s->is_pressed) {
        s->is_pressed = true;
        s->press_uptime_ms = uptime_ms;
        s->press_start_time = s->current_time;
        /* Expire the arm against uptime before this press can use it, then
         * consume it: no later press may clear the bond. */
        s->unpair_press =
            s->unpair_armed && (uptime_ms - s->unpair_arm_uptime_ms) <= BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS;
        s->unpair_armed = false;
    } else if (!pressed && s->is_pressed) {
        s->is_pressed = false;
        s->release_time = s->current_time;

        // Check for triple tap, then double tap
        uint32_t press_duration = (s->release_time - s->press_start_time) * interval;
        if (press_duration < BUTTON_GESTURE_TAP_THRESHOLD_MS && s->triple_armed &&
            (uptime_ms - s->triple_arm_uptime_ms) <= BUTTON_GESTURE_TRIPLE_TAP_WINDOW_MS) {
            event = BUTTON_GESTURE_TRIPLE_TAP;
            s->triple_armed = false;
            s->last_tap_time = 0; // The third tap is not also a single tap
        } else if (press_duration < BUTTON_GESTURE_TAP_THRESHOLD_MS) {
            if (s->last_tap_time > 0 &&
                (s->current_time - s->last_tap_time) * interval < BUTTON_GESTURE_DOUBLE_TAP_WINDOW_MS) {
                event = BUTTON_GESTURE_DOUBLE_TAP;
                s->last_tap_time = 0; // Reset double-tap / single-tap detection
            } else {
                s->last_tap_time = s->current_time;
            }
        }
    }

    if (s->unpair_armed && (uptime_ms - s->unpair_arm_uptime_ms) > BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS) {
        s->unpair_armed = false;
    }
    if (s->triple_armed && (uptime_ms - s->triple_arm_uptime_ms) > BUTTON_GESTURE_TRIPLE_TAP_WINDOW_MS) {
        s->triple_armed = false;
    }

    // Check for single tap
    if (!pressed && !s->is_pressed) {
        uint32_t press_duration = (s->release_time - s->press_start_time) * interval;
        if (press_duration < BUTTON_GESTURE_TAP_THRESHOLD_MS && s->last_tap_time > 0 &&
            (s->current_time - s->press_start_time) * interval > BUTTON_GESTURE_TAP_THRESHOLD_MS) {
            event = BUTTON_GESTURE_SINGLE_TAP;
            s->last_tap_time = 0;
        } else if ((s->current_time - s->press_start_time) * interval > BUTTON_GESTURE_TAP_THRESHOLD_MS) {
            event = BUTTON_GESTURE_RELEASE;
        }
    }

    // Check for long press
    if (s->is_pressed && (s->current_time - s->press_start_time) * interval >= BUTTON_GESTURE_LONG_PRESS_MS) {
        event = BUTTON_GESTURE_LONG_PRESS;
    }

    result.event = event;

    if (event == BUTTON_GESTURE_SINGLE_TAP) {
        s->last_event = event;
        s->unpair_armed = false;
        s->triple_armed = false;
        result.one_shot = true;
    }

    if (event == BUTTON_GESTURE_DOUBLE_TAP) {
        s->last_event = event;
        s->unpair_armed = true;
        s->unpair_arm_uptime_ms = uptime_ms;
        s->unpair_press = false;
        s->triple_armed = true;
        s->triple_arm_uptime_ms = uptime_ms;
        result.one_shot = true;
    }

    /* The third press already consumed the reset arm when it started. */
    if (event == BUTTON_GESTURE_TRIPLE_TAP) {
        s->last_event = event;
        s->unpair_armed = false;
        result.one_shot = true;
        result.add_device = true;
    }

    // Long press, one time event
    if (event == BUTTON_GESTURE_LONG_PRESS && s->last_event != BUTTON_GESTURE_LONG_PRESS) {
        s->last_event = event;
        result.one_shot = true;
        s->triple_armed = false;
        if (s->unpair_press) {
            result.clear_bonds = true;
        } else {
            result.power_off = true;
        }
        s->unpair_press = false;
    }

    // A press released before the long press threshold used up its arm.
    if (!s->is_pressed) {
        s->unpair_press = false;
    }

    // Releases, one time event
    if (event == BUTTON_GESTURE_RELEASE && s->last_event != BUTTON_GESTURE_RELEASE) {
        s->last_event = event;
        result.one_shot = true;

        // Reset
        s->current_time = 0;
        s->press_start_time = 0;
        s->release_time = 0;
        s->last_tap_time = 0;
    }

    return result;
}

#endif // BUTTON_GESTURE_H
