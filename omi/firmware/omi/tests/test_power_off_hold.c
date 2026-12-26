/* Issue #25872: the configurable button power-off hold. Runs the production
 * settings owner and the 19B10018 GATT write/read logic against a faultable
 * in-memory store, plus the hold helpers the button uses. */
#include <assert.h>
#include <stdio.h>

#include "../src/lib/core/button_hold.h"
#include "../src/lib/core/power_off_hold_gatt.h"
#include "../src/settings.c"

int safe_mode_settings_set(const char *name, size_t len, settings_read_cb read_cb, void *arg)
{
    (void) name;
    (void) len;
    (void) read_cb;
    (void) arg;
    return -ENOENT;
}

static void sys_put_le16(uint16_t value, uint8_t out[2])
{
    out[0] = (uint8_t) value;
    out[1] = (uint8_t) (value >> 8);
}

static uint16_t sys_get_le16(const uint8_t in[2])
{
    return (uint16_t) (in[0] | (in[1] << 8));
}

static uint8_t persisted[4];
static bool stored;
static size_t stored_len = sizeof(uint16_t);
static int save_error;
static unsigned writes;

static int read_hold(void *arg, void *destination, size_t length)
{
    (void) arg;
    memcpy(destination, persisted, length);
    return (int) length;
}

int settings_subsys_init(void)
{
    return 0;
}

/* Like Zephyr's settings_call_set_handler(), a handler error is logged and
 * loading carries on; it never fails app_settings_init(). */
int settings_load_subtree(const char *name)
{
    assert(strcmp(name, "omi") == 0);
    if (stored) {
        (void) registered_settings_set("power_off_hold_ms", stored_len, read_hold, NULL);
    }
    return 0;
}

int settings_save_one(const char *name, const void *value, size_t len)
{
    assert(strcmp(name, "omi/power_off_hold_ms") == 0);
    assert(len == sizeof(uint16_t));
    writes++;
    if (save_error) {
        return save_error;
    }
    memcpy(persisted, value, len);
    stored = true;
    stored_len = len;
    return 0;
}

static void store_raw(uint16_t value, size_t len)
{
    sys_put_le16(value, persisted);
    stored = true;
    stored_len = len;
}

static ssize_t gatt_write(uint16_t value)
{
    uint8_t buf[2];
    sys_put_le16(value, buf);
    return power_off_hold_gatt_write(buf, sizeof(buf), 0);
}

static uint16_t gatt_read(void)
{
    uint8_t out[2];
    power_off_hold_gatt_value(out);
    return sys_get_le16(out);
}

static void test_settings_and_persistence(void)
{
    /* Fresh device: 3 s. */
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);

    assert(app_settings_power_off_hold_valid(0));
    assert(app_settings_power_off_hold_valid(2000));
    assert(app_settings_power_off_hold_valid(9000));
    assert(!app_settings_power_off_hold_valid(1));
    assert(!app_settings_power_off_hold_valid(1999));
    assert(!app_settings_power_off_hold_valid(9001));
    assert(!app_settings_power_off_hold_valid(10000));

    /* Out of range: rejected without touching the store. */
    assert(app_settings_save_power_off_hold_ms(1999) == -EINVAL);
    assert(writes == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);

    /* Saved, and survives a reboot (reload). */
    assert(app_settings_save_power_off_hold_ms(5000) == 0);
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 5000);

    /* A failed save keeps the previous value. */
    save_error = -EIO;
    assert(app_settings_save_power_off_hold_ms(8000) == -EIO);
    assert(app_settings_get_power_off_hold_ms() == 5000);
    save_error = 0;

    /* Disabled persists. */
    assert(app_settings_save_power_off_hold_ms(0) == 0);
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 0);

    /* Corrupt records read as the 3 s default and never fail init. */
    store_raw(500, sizeof(uint16_t));
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);
    store_raw(9001, sizeof(uint16_t));
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);
    assert(app_settings_save_power_off_hold_ms(5000) == 0);
    store_raw(5000, 1); /* wrong size, after a valid value was in effect */
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);
    store_raw(5000, 3);
    assert(app_settings_init() == 0);
    assert(app_settings_get_power_off_hold_ms() == 3000);
}

static void test_gatt_write_and_read(void)
{
    stored = false;
    assert(app_settings_init() == 0);
    assert(gatt_read() == 3000);

    /* Boundaries. */
    assert(gatt_write(0) == 2 && gatt_read() == 0);
    assert(gatt_write(2000) == 2 && gatt_read() == 2000);
    assert(gatt_write(9000) == 2 && gatt_read() == 9000);
    assert(gatt_write(1999) == BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED));
    assert(gatt_write(9001) == BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED));
    assert(gatt_write(10000) == BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED));
    assert(gatt_read() == 9000);

    /* Little-endian on the wire. */
    uint8_t le[2] = {0x88, 0x13}; /* 5000 */
    assert(power_off_hold_gatt_write(le, 2, 0) == 2 && gatt_read() == 5000);
    uint8_t out[2];
    power_off_hold_gatt_value(out);
    assert(out[0] == 0x88 && out[1] == 0x13);

    /* Shape errors. */
    uint8_t three[3] = {0x88, 0x13, 0};
    assert(power_off_hold_gatt_write(le, 1, 0) == BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN));
    assert(power_off_hold_gatt_write(three, 3, 0) == BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN));
    assert(power_off_hold_gatt_write(le, 2, 1) == BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET));

    /* A failed save is Unlikely Error and keeps the old value. */
    save_error = -EIO;
    assert(gatt_write(2000) == BT_GATT_ERR(BT_ATT_ERR_UNLIKELY));
    assert(gatt_read() == 5000);
    save_error = 0;

    /* What the GATT write stores is what a reboot loads. */
    assert(gatt_write(7000) == 2);
    assert(app_settings_init() == 0);
    assert(gatt_read() == 7000);
}

static void test_hold_helpers(void)
{
    assert(button_power_off_hold_effective_ms(3000) == 3000);
    assert(button_power_off_hold_effective_ms(2000) == 2000);
    assert(button_power_off_hold_effective_ms(9000) == 9000);
    assert(button_power_off_hold_effective_ms(0) == FORCED_POWER_OFF_TIME);
    assert(button_power_off_hold_effective_ms(60000) == FORCED_POWER_OFF_TIME);

    assert(!button_power_off_hold_ticks(2000));
    assert(!button_power_off_hold_ticks(3000));
    assert(button_power_off_hold_ticks(5000));
    assert(button_power_off_hold_ticks(FORCED_POWER_OFF_TIME));
}

int main(void)
{
    test_settings_and_persistence();
    test_gatt_write_and_read();
    test_hold_helpers();
    puts("power-off hold settings, 19B10018 GATT write/read and hold helper tests passed");
    return 0;
}
