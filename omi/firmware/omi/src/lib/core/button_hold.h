#ifndef BUTTON_HOLD_H
#define BUTTON_HOLD_H

#include <stdbool.h>
#include <stdint.h>

/* A hold this long always powers off, whatever the configured hold, so an app
 * can never take the manual power-off away from the user (issue #25872). */
#define FORCED_POWER_OFF_TIME 10000

/* The long-press time the gesture state machine uses for a configured
 * power-off hold (0 = configurable power-off disabled): the configured hold,
 * or only the fixed 10 s fallback. It can never exceed the fallback. */
static inline uint32_t button_power_off_hold_effective_ms(uint16_t hold_ms)
{
    if (hold_ms == 0 || hold_ms > FORCED_POWER_OFF_TIME) {
        return FORCED_POWER_OFF_TIME;
    }
    return hold_ms;
}

/* The hold setting is invisible on the device, so a press that passes the
 * default 3 s without powering off (the hold is longer, or disabled) gets one
 * short haptic tick at 3 s. */
#define BUTTON_HOLD_TICK_AT_MS 3000
#define BUTTON_HOLD_TICK_HAPTIC_MS 50

static inline bool button_power_off_hold_ticks(uint32_t long_press_ms)
{
    return long_press_ms > BUTTON_HOLD_TICK_AT_MS;
}

#endif // BUTTON_HOLD_H
