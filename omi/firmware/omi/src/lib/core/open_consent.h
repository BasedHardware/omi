#pragma once
#include <stdbool.h>
#include <stdint.h>
/* A confirmation belongs to the requesting connection for at most 15 seconds. */
static inline bool
open_consent_valid(bool same_link, bool bonded_encrypted, int64_t press, int64_t now, int64_t request)
{
    return same_link && bonded_encrypted && press > request && now - request < 15000;
}
