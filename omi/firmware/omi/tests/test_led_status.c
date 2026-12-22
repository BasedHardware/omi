/* Host check of the production RGB policy, including mute colours. */
#include <assert.h>
#include <stdio.h>

#include "../src/lib/core/led_status.c"

static struct omi_led_rgb eval(struct omi_led_status_input in)
{
    struct omi_led_rgb out;
    omi_led_status_eval(&in, &out);
    return out;
}

int main(void)
{
    struct omi_led_status_input idle = {
        .connected = true,
        .muted = false,
    };
    struct omi_led_rgb out = eval(idle);
    assert(!out.leds_off && out.blue && !out.red && !out.green);

    idle.muted = true;
    out = eval(idle);
    assert(out.red && out.green && !out.blue); /* connected + muted = yellow */

    idle.connected = false;
    out = eval(idle);
    assert(out.red && !out.green && !out.blue); /* disconnected stays red while muted */

    idle.muted = false;
    out = eval(idle);
    assert(out.red && !out.green && !out.blue);

    idle.is_off = true;
    idle.connected = true;
    out = eval(idle);
    assert(out.leds_off);

    struct omi_led_status_input charging = {
        .charging_light = true,
        .connected = true,
        .muted = true,
        .blink_toggle = false,
    };
    out = eval(charging);
    assert(!out.green && out.blue && !out.red && out.next_blink_toggle); /* charging keeps connection colour */

    charging.blink_toggle = true;
    out = eval(charging);
    assert(out.green && !out.blue && !out.red && !out.next_blink_toggle);

    charging.battery_full = true;
    out = eval(charging);
    assert(out.green && !out.blue && !out.red);

    struct omi_led_status_input clock = {
        .clock_warning = true,
        .connected = true,
        .muted = true,
        .blink_toggle = true,
        .charging_light = true,
    };
    out = eval(clock);
    assert(out.red && out.green && !out.blue && !out.next_blink_toggle);

    clock.blink_toggle = false;
    clock.charging_light = false;
    out = eval(clock);
    assert(!out.red && !out.green && out.blue && out.next_blink_toggle);

    puts("led status mute and priority tests passed");
    return 0;
}
