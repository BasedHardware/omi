#include <stdio.h>

#include "../src/ota_policy.h"

static int failures;
#define CHECK(c)                                                                                                       \
    do {                                                                                                               \
        if (!(c)) {                                                                                                    \
            printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c);                                                         \
            failures++;                                                                                                \
        }                                                                                                              \
    } while (0)

int main(void)
{
    CHECK(ota_rx_stalled(31000, 0, OTA_RX_STALL_TIMEOUT_MS) == 1);
    CHECK(ota_rx_stalled(1000, 0, OTA_RX_STALL_TIMEOUT_MS) == 0);
    CHECK(ota_rx_stalled(30000, 0, OTA_RX_STALL_TIMEOUT_MS) == 0);
    /* millis() wrap: 20 ms elapsed across the 32-bit boundary is not a stall. */
    CHECK(ota_rx_stalled(10, 0xFFFFFFF6u, OTA_RX_STALL_TIMEOUT_MS) == 0);
    printf("ota_policy: %d failures\n", failures);
    return failures ? 1 : 0;
}
