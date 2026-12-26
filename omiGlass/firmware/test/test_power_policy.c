#include <stdio.h>

#include "../src/power_policy.h"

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
    CHECK(light_sleep_allowed(1, 0, 0, 6000) == 1);
    CHECK(light_sleep_allowed(0, 0, 0, 6000) == 0);
    CHECK(light_sleep_allowed(1, 1, 0, 6000) == 0);
    CHECK(light_sleep_allowed(1, 0, 1, 6000) == 0);
    CHECK(light_sleep_allowed(1, 0, 0, 4999) == 0);
    printf("power_policy: %d failures\n", failures);
    return failures ? 1 : 0;
}
