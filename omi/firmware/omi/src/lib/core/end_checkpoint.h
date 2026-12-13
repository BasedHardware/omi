#pragma once
#include <stdbool.h>
#include <stdint.h>

/* The nrfx software request primes the first DMA buffer. Every subsequent
 * request is the STARTED edge for the next full Opus frame. A stop or
 * overflow invalidates the active ordinal, but never recycles the sequence. */
struct capture_cursor {
    uint32_t sequence;
    bool primed;
    bool active;
};

static inline uint32_t capture_next(uint32_t sequence)
{
    return sequence == UINT32_MAX ? 1U : sequence + 1U;
}

static inline uint32_t capture_at_tap(const struct capture_cursor *cursor, bool started_pending)
{
    if (started_pending && cursor->primed) {
        return capture_next(cursor->sequence);
    }
    return cursor->active ? cursor->sequence : 0;
}

static inline void capture_pdm_request(struct capture_cursor *cursor, bool requested)
{
    cursor->active = requested && cursor->primed;
    if (cursor->active) {
        cursor->sequence = capture_next(cursor->sequence);
    }
    cursor->primed = requested;
}

/* Called after the sender submitted every fragment of the target frame.
 * The validity bit distinguishes packet zero from an absent checkpoint. */
static inline uint32_t end_checkpoint_marker(bool submitted, uint16_t next_packet)
{
    return submitted ? (0x10000U | (uint16_t) (next_packet - 1U)) : 0U;
}
