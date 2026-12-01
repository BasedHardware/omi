/* Advertising and the GAP Device Name carry only the generic product name. A
 * saved device name is private: it stays behind encrypted characteristic 14
 * and must never reach the scan response the production fragment builds. */
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define CONFIG_BT_DEVICE_NAME "Omi"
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
static const struct bt_data *published;
static size_t published_len;
static unsigned starts;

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
    published = sd;
    published_len = sd_len;
    ++starts;
    return 0;
}

#include "advertising.inc"

int main(void)
{
    assert(start_advertising() == 0 && starts == 1);
    assert(published_len == 2);
    assert(published[0].type == BT_DATA_UUID16_ALL);
    assert(published[1].type == BT_DATA_NAME_COMPLETE);
    assert(published[1].data_len == strlen(CONFIG_BT_DEVICE_NAME));
    assert(memcmp(published[1].data, CONFIG_BT_DEVICE_NAME, published[1].data_len) == 0);
    puts("advertising publishes only the generic product name");
    return 0;
}
