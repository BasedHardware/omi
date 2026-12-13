/* Advertising carries only the hardware-derived default name (`Omi XXXX`, or
 * the generic product name when the hardware ID cannot be read). A saved
 * device name is private: it stays behind encrypted characteristic 14 and must
 * never reach the scan response the production fragment builds. */
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "lib/core/unit_id.h"

#define CONFIG_BT_DEVICE_NAME "Omi"
#define MAX_DEVICE_NAME_LEN 26
#define BUILD_ASSERT _Static_assert
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BT_DATA_UUID16_ALL 3
#define BT_DATA_NAME_COMPLETE 9
#define BT_UUID_DIS_VAL 0x180A
#define BT_UUID_16_ENCODE(x) 0x0A, 0x18
#define BT_DATA_BYTES(type, ...)                                                                                       \
    {                                                                                                                  \
        type, sizeof((uint8_t[]){__VA_ARGS__}), (uint8_t[])                                                            \
        {                                                                                                              \
            __VA_ARGS__                                                                                                \
        }                                                                                                              \
    }
// clang-format off: local and CI versions disagree on a brace in a macro body.
#define BT_DATA(type, pointer, length) {type, length, (const uint8_t *) (pointer)}
// clang-format on
struct bt_data {
    uint8_t type;
    size_t data_len;
    const uint8_t *data;
};
static const struct bt_data bt_ad[] = {{0, 0, NULL}};
static char published_name[MAX_DEVICE_NAME_LEN];
static unsigned starts;
static int hardware_id_error;

int unit_id_get(char *out, size_t len)
{
    if (hardware_id_error) {
        return hardware_id_error;
    }
    assert(len == UNIT_ID_HEX_LEN + 1);
    memcpy(out, "0123456789AB0BEE", len);
    return 0;
}

/* Production picks identity- or private-address parameters by bond state. */
static const void *advertising_param(void)
{
    return NULL;
}

static int
bt_le_adv_start(const void *params, const struct bt_data *ad, size_t ad_len, const struct bt_data *sd, size_t sd_len)
{
    (void) params;
    assert(ad == bt_ad && ad_len == ARRAY_SIZE(bt_ad));
    assert(sd_len == 2);
    assert(sd[0].type == BT_DATA_UUID16_ALL && sd[0].data_len == 2);
    assert(sd[0].data[0] == 0x0A && sd[0].data[1] == 0x18);
    assert(sd[1].type == BT_DATA_NAME_COMPLETE && sd[1].data_len < sizeof(published_name));
    /* Two AD structures, each with a length and a type byte, fit one scan response. */
    assert(4 + sd[0].data_len + sd[1].data_len <= 31);
    memcpy(published_name, sd[1].data, sd[1].data_len);
    published_name[sd[1].data_len] = '\0';
    ++starts;
    return 0;
}

#include "advertising.inc"

int main(void)
{
    /* Before the hardware ID is read, and when it cannot be read: generic name. */
    assert(start_advertising() == 0 && starts == 1);
    assert(strcmp(published_name, "Omi") == 0);
    hardware_id_error = -EIO;
    prepare_default_device_name();
    assert(start_advertising() == 0 && strcmp(published_name, "Omi") == 0);

    hardware_id_error = 0;
    prepare_default_device_name();
    assert(start_advertising() == 0 && starts == 3);
    assert(strcmp(published_name, "Omi 0BEE") == 0);
    puts("advertising publishes only the hardware-derived default name");
    return 0;
}
