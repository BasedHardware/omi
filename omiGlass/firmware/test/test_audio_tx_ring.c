#include <stdio.h>

#include "../src/audio_tx_ring.h"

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
    /* Writer wrapped and caught up to a stalled reader: 50 bytes free. */
    CHECK(audio_tx_can_write(2500, 2550, 162, 2592) == 0);
    /* Empty ring takes a full frame. */
    CHECK(audio_tx_can_write(0, 0, 162, 2592) == 1);
    /* Exactly the free space: accepting would make write == read look empty. */
    CHECK(audio_tx_can_write(2430, 0, 162, 2592) == 0);
    CHECK(audio_tx_can_write(2429, 0, 162, 2592) == 1);
    /* Wrapping write with room before the reader. */
    CHECK(audio_tx_can_write(2500, 300, 162, 2592) == 1);
    CHECK(audio_tx_can_write(0, 0, 0, 2592) == 0);
    CHECK(audio_tx_can_write(0, 0, 2592, 2592) == 0);
    printf("audio_tx_ring: %d failures\n", failures);
    return failures ? 1 : 0;
}
