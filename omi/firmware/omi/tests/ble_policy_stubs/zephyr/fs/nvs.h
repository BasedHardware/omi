/* Host stub: the NVS surface src/bond_store.c reads through. */
#ifndef BLE_POLICY_STUB_NVS_H
#define BLE_POLICY_STUB_NVS_H

#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

struct nvs_fs {
    int unused;
};

ssize_t nvs_read(struct nvs_fs *fs, uint16_t id, void *data, size_t len);

#endif
