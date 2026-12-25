/* Runs the DevKit's real main() with one start-up step failing at a time. */
#include <assert.h>
#include <setjmp.h>

#include "fake_zephyr.h"

#define POWER_RESETREAS_DOG_Msk 1
#define POWER_RESETREAS_NFC_Msk 2
#define POWER_RESETREAS_RESETPIN_Msk 4
#define POWER_RESETREAS_SREQ_Msk 8
#define POWER_RESETREAS_LOCKUP_Msk 16
#define CONFIG_BT_DIS_MODEL ""
#define CONFIG_BT_DIS_FW_REV_STR ""
#define CONFIG_BT_DIS_HW_REV_STR ""
static struct {
    uint32_t RESETREAS, DCDCEN, DCDCEN0;
} fake_power;
#define NRF_POWER (&fake_power)

#define main device_main
#include "../src/main.c"
#undef main

enum step { NONE, LED, BATTERY, CHARGE, BUTTON, SPEAKER, CARD, HAPTIC, USB, TRANSPORT, CODEC, MIC };
static enum step failing;
static bool advertising, storage_running, mic_running, chimed, wdt_running;
static int feeds;
static jmp_buf in_main_loop;

const struct device fake_device;
bool is_off, usb_charge;

#define STEP(s) (failing == (s) ? -EIO : 0)
void k_msleep(int ms)
{
    if (mic_running && ms == 500) {
        longjmp(in_main_loop, 1);
    }
}
bool device_is_ready(const struct device *d)
{
    return true;
}
int pm_device_action_run(const struct device *d, int a)
{
    return 0;
}
int gpio_pin_get_dt(const struct gpio_dt_spec *s)
{
    return 0;
}
int led_start()
{
    return STEP(LED);
}
void set_led_red(bool on) {}
void set_led_green(bool on) {}
void set_led_blue(bool on) {}
int watchdog_init(void)
{
    wdt_running = true;
    return 0;
}
void watchdog_feed(void)
{
    ++feeds;
}
int battery_init(void)
{
    return STEP(BATTERY);
}
int battery_charge_start(void)
{
    return STEP(CHARGE);
}
int button_init()
{
    return STEP(BUTTON);
}
void activate_button_work() {}
int speaker_init()
{
    return STEP(SPEAKER);
}
int play_boot_sound(void)
{
    assert(failing != SPEAKER);
    chimed = true;
    return 0;
}
int mount_sd_card(void)
{
    return STEP(CARD);
}
int storage_init()
{
    storage_running = true;
    return 0;
}
int init_haptic_pin()
{
    return STEP(HAPTIC);
}
void play_haptic_milli(uint32_t ms) {}
int init_usb()
{
    return STEP(USB);
}
int transport_start()
{
    if (STEP(TRANSPORT))
        return -EIO;
    assert(!advertising);
    advertising = true;
    return 0;
}
int broadcast_audio_packets(uint8_t *b, size_t n)
{
    return 0;
}
int codec_receive_pcm(int16_t *d, size_t n)
{
    return 0;
}
void set_codec_callback(codec_callback cb) {}
int codec_start()
{
    return STEP(CODEC);
}
void set_mic_callback(mix_handler cb) {}
int mic_start()
{
    if (STEP(MIC))
        return -EIO;
    mic_running = true;
    return 0;
}

/* Returns true when the main loop is reached, i.e. the watchdog stays fed. */
static bool boot(enum step s)
{
    failing = s;
    advertising = storage_running = mic_running = chimed = wdt_running = false;
    feeds = 0;
    if (setjmp(in_main_loop)) {
        assert(feeds > 0);
        return true;
    }
    device_main();
    return false;
}

int main(void)
{
    assert(boot(NONE) && advertising && storage_running && mic_running && chimed);

    /* No card: everything else starts, and nothing serves storage. */
    assert(boot(CARD) && advertising && mic_running && chimed && !storage_running);

    /* Any other part that fails before Bluetooth: a phone still finds the device,
     * and the watchdog, already running, restarts it. */
    const enum step before_bluetooth[] = {LED, BATTERY, CHARGE, BUTTON, SPEAKER, HAPTIC, USB};
    for (size_t i = 0; i < ARRAY_SIZE(before_bluetooth); i++) {
        assert(!boot(before_bluetooth[i]) && advertising && wdt_running && !mic_running);
    }

    /* A part that fails after Bluetooth started leaves it running until the restart. */
    assert(!boot(CODEC) && advertising && wdt_running);
    assert(!boot(MIC) && advertising && wdt_running);

    puts("devkit boot tests passed");
    return 0;
}
