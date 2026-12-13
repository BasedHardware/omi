/* Host stub: the settings_nvs backend layout src/bond_store.c checks against. */
#ifndef BLE_POLICY_STUB_SETTINGS_NVS_H
#define BLE_POLICY_STUB_SETTINGS_NVS_H

#include <stdint.h>
#include <zephyr/fs/nvs.h>
#include <zephyr/settings/settings.h>

#define NVS_NAMECNT_ID 0x8000
#define NVS_NAME_ID_OFFSET 0x4000

struct settings_nvs {
    struct settings_store cf_store;
    struct nvs_fs cf_nvs;
    uint16_t last_name_id;
    const void *flash_dev;
};

#endif
