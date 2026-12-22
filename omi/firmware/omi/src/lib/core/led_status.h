#ifndef LED_STATUS_H
#define LED_STATUS_H

#include <stdbool.h>

/**
 * Idle / charging / clock-warning RGB policy for the CV1 pendant.
 *
 * Mute colours apply only in the idle connected/disconnected path:
 *   connected + capturing -> blue
 *   connected + muted     -> yellow (red + green)
 *   disconnected          -> red
 * Charging, a full battery, an unset clock, and power-off keep their
 * existing patterns and take priority over mute.
 */
struct omi_led_status_input {
    bool is_off;
    bool charging_light;
    bool battery_full;
    bool clock_warning;
    bool connected;
    bool muted;
    bool blink_toggle;
};

struct omi_led_rgb {
    bool red;
    bool green;
    bool blue;
    bool leds_off;
    bool next_blink_toggle;
};

void omi_led_status_eval(const struct omi_led_status_input *in, struct omi_led_rgb *out);

#endif /* LED_STATUS_H */
