#ifndef BUTTON_HOLD_H
#define BUTTON_HOLD_H

#include <stdbool.h>
#include <stdint.h>

/* A hold this long always powers off, whatever the configured hold, so an app
 * can never take the manual power-off away from the user (issue #25872). */
#define FORCED_POWER_OFF_TIME 10000

/* The long-press time the gesture state machine should use for a configured
 * power-off hold (0 = configurable power-off disabled). Only the fixed 10 s
 * fallback applies when it is disabled; the configured hold can never be
 * longer than the fallback. */
static inline uint32_t button_power_off_hold_effective_ms(uint16_t hold_ms)
{
    if (hold_ms == 0 || hold_ms > FORCED_POWER_OFF_TIME) {
        return FORCED_POWER_OFF_TIME;
    }
    return hold_ms;
}

/* Whether a power-off at this configured hold is the forced fallback. */
static inline bool button_power_off_is_forced(uint16_t hold_ms)
{
    return button_power_off_hold_effective_ms(hold_ms) == FORCED_POWER_OFF_TIME;
}

#endif
