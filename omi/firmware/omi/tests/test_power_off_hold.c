/* Issue #25872: the configurable button power-off hold. Runs the production
 * settings owner against a faultable in-memory store, plus the hold decision. */
#include <assert.h>
#include <stdio.h>

#include "../src/lib/core/button_hold.h"
#include "../src/settings.c"

int safe_mode_settings_set(const char *name, size_t len, settings_read_cb read_cb, void *arg)
{
    (void) name;
    (void) len;
    (void) read_cb;
    (void) arg;
    return -ENOENT;
}

static uint16_t persisted;
static bool stored;
static size_t stored_len = sizeof(uint16_t);
static int save_error;
static unsigned writes;

static int read_hold(void *arg, void *destination, size_t length)
{
    (void) arg;
    memcpy(destination, &persisted, length);
    return (int) length;
}

int settings_subsys_init(void)
{
    return 0;
}

int settings_load_subtree(const char *name)
{
    assert(strcmp(name, "omi") == 0);
    return stored ? registered_settings_set("power_off_hold_ms", stored_len, read_hold, NULL) : 0;
}

int settings_save_one(const char *name, const void *value, size_t len)
{
    assert(strcmp(name, "omi/power_off_hold_ms") == 0);
    assert(len == sizeof(uint16_t));
    writes++;
    if (save_error) {
        return save_error;
    }
    memcpy(&persisted, value, len);
    stored = true;
    return 0;
}

static void test_settings(void)
{
    /* Fresh device: 3 s default. */
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);

    /* Range: 0 (off) or 2000-9000 ms. */
    assert(app_settings_power_off_hold_valid(0));
    assert(app_settings_power_off_hold_valid(2000));
    assert(app_settings_power_off_hold_valid(9000));
    assert(!app_settings_power_off_hold_valid(1));
    assert(!app_settings_power_off_hold_valid(1999));
    assert(!app_settings_power_off_hold_valid(9001));
    assert(!app_settings_power_off_hold_valid(10000));

    /* An out-of-range value is rejected without touching the store. */
    assert(app_settings_save_power_off_hold_ms(1000) == -EINVAL);
    assert(writes == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);

    /* A valid value is saved and survives a reload (reboot). */
    assert(app_settings_save_power_off_hold_ms(5000) == 0);
    assert(app_settings_get_power_off_hold_ms() == 5000);
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 5000);

    /* A failed save keeps the previous value. */
    save_error = -EIO;
    assert(app_settings_save_power_off_hold_ms(8000) == -EIO);
    assert(app_settings_get_power_off_hold_ms() == 5000);
    save_error = 0;

    /* Disabling is allowed and persists. */
    assert(app_settings_save_power_off_hold_ms(0) == 0);
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 0);

    /* A corrupt stored value falls back to the 3 s default. */
    persisted = 500;
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);

    /* A stored record of the wrong size is refused. */
    persisted = 5000;
    stored_len = 1;
    assert(app_settings_init() != 0);
    stored_len = sizeof(uint16_t);
}

static void test_hold_decision(void)
{
    /* The configured hold is the long-press time... */
    assert(button_power_off_hold_effective_ms(3000) == 3000);
    assert(!button_power_off_is_forced(3000));
    assert(button_power_off_hold_effective_ms(2000) == 2000);
    assert(button_power_off_hold_effective_ms(9000) == 9000);
    assert(!button_power_off_is_forced(9000));
    /* ...disabled leaves only the forced 10 s fallback... */
    assert(button_power_off_hold_effective_ms(0) == FORCED_POWER_OFF_TIME);
    assert(button_power_off_is_forced(0));
    /* ...and no value can push the power-off past the fallback. */
    assert(button_power_off_hold_effective_ms(60000) == FORCED_POWER_OFF_TIME);
}

int main(void)
{
    test_settings();
    test_hold_decision();
    puts("power-off hold settings and decision tests passed");
    return 0;
}
