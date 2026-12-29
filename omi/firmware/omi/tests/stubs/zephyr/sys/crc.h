#ifndef Z_STUB_CRC_H
#define Z_STUB_CRC_H

#include <stddef.h>
#include <stdint.h>

static inline uint32_t crc32_ieee_update(uint32_t crc, const uint8_t *data, size_t len)
{
    crc = ~crc;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (int b = 0; b < 8; b++) {
            crc = (crc >> 1) ^ ((crc & 1U) ? 0xEDB88320U : 0U);
        }
    }
    return ~crc;
}

static inline uint32_t crc32_ieee(const uint8_t *data, size_t len)
{
    return crc32_ieee_update(0U, data, len);
}

#endif
