#include "led_status.h"

void omi_led_status_eval(const struct omi_led_status_input *in, struct omi_led_rgb *out)
{
    out->red = false;
    out->green = false;
    out->blue = false;
    out->leds_off = false;
    out->next_blink_toggle = in->blink_toggle;

    if (in->is_off) {
        out->leds_off = true;
        return;
    }

    if (in->clock_warning) {
        out->green = in->charging_light;
        out->blue = !in->blink_toggle && in->connected;
        out->red = in->blink_toggle;
        out->next_blink_toggle = !in->blink_toggle;
        return;
    }

    if (in->charging_light) {
        if (in->battery_full) {
            out->green = true;
            return;
        }
        out->green = in->blink_toggle;
        out->blue = !in->blink_toggle && in->connected;
        out->red = !in->blink_toggle && !in->connected;
        out->next_blink_toggle = !in->blink_toggle;
        return;
    }

    if (!in->connected) {
        out->red = true;
        return;
    }

    if (in->muted) {
        /* Yellow: connected and paused. */
        out->red = true;
        out->green = true;
        return;
    }

    out->blue = true;
}
