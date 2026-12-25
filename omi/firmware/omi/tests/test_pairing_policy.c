#include <stdio.h>

#include "../src/lib/core/pairing_policy.h"

static int failures = 0;

static void check(int condition, const char *what)
{
    if (!condition) {
        printf("FAIL: %s\n", what);
        failures++;
    } else {
        printf("ok: %s\n", what);
    }
}

int main(void)
{
    const uint8_t bonding = PAIRING_AUTH_REQ_BONDING;
    check(pairing_admits(true, bonding, 0) == PAIRING_ADMIT, "an unpaired pendant admits the first bond");
    check(pairing_admits(true, 0, 0) == PAIRING_REFUSE_NOT_BONDING, "a non-bonding request is refused");
    check(pairing_admits(true, bonding, 1) == PAIRING_REFUSE_OWNED, "an owned pendant refuses another phone");
    check(pairing_admits(false, bonding, 0) == PAIRING_REFUSE_CLOSED,
          "an unproven bond clear, or SAFE, keeps enrollment closed");
    if (failures) {
        printf("%d pairing policy check(s) failed\n", failures);
        return 1;
    }
    printf("All pairing policy checks passed\n");
    return 0;
}
