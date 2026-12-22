/* Production mute feedback: two pulses to mute, one pulse to capture. */
#include <assert.h>
#include <stdio.h>

#define CONFIG_OMI_ENABLE_HAPTIC 1
#include "../src/lib/core/capture_mute_feedback.c"

static unsigned pulses;
static unsigned led_updates;

void play_haptic_pulses(uint8_t count)
{
    pulses = count;
}

void set_led_state(void)
{
    led_updates++;
}

int main(void)
{
    capture_mute_feedback(true);
    assert(pulses == 2 && led_updates == 1);
    capture_mute_feedback(false);
    assert(pulses == 1 && led_updates == 2);
    puts("capture mute feedback pulse tests passed");
    return 0;
}
