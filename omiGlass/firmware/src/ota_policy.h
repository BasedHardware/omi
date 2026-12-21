#ifndef OMIGLASS_OTA_POLICY_H
#define OMIGLASS_OTA_POLICY_H

#include <stdint.h>

/* Abort a download that has received no body bytes for this long. */
#define OTA_RX_STALL_TIMEOUT_MS 30000u

/* True once no body bytes have arrived for longer than budget_ms (wrap-safe). */
static inline int ota_rx_stalled(uint32_t now_ms, uint32_t last_rx_ms, uint32_t budget_ms)
{
    return (uint32_t) (now_ms - last_rx_ms) > budget_ms;
}

#endif
