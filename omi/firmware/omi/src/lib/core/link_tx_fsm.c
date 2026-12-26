#include "link_tx_fsm.h"

#include <errno.h>
#include <stddef.h>

static uint32_t next_nonzero_gen(uint32_t gen)
{
    gen++;
    if (gen == 0U) {
        gen = 1U;
    }
    return gen;
}

uint8_t omi_link_tx_compute_capacity(uint16_t conn_tx_max, uint16_t acl_tx_count, uint16_t reserved_slots)
{
    uint16_t pool = (conn_tx_max < acl_tx_count) ? conn_tx_max : acl_tx_count;
    if (pool <= reserved_slots) {
        return 1U;
    }
    uint16_t cap = (uint16_t) (pool - reserved_slots);
    return (cap > UINT8_MAX) ? UINT8_MAX : (uint8_t) cap;
}

void omi_link_tx_fsm_init(struct omi_link_tx_fsm *fsm, uint8_t tx_capacity)
{
    if (!fsm) {
        return;
    }
    fsm->state = OMI_LINK_IDLE;
    fsm->generation = 1U;
    fsm->tx_capacity = (tx_capacity > 0U) ? tx_capacity : 1U;
    fsm->tx_in_flight = 0U;
    fsm->tx_open = false;
}

bool omi_link_tx_fsm_on_adv_started(struct omi_link_tx_fsm *fsm)
{
    if (!fsm) {
        return false;
    }
    if (fsm->state == OMI_LINK_IDLE || fsm->state == OMI_LINK_STOPPED) {
        fsm->state = OMI_LINK_ADVERTISING;
        fsm->tx_open = false;
        fsm->tx_in_flight = 0U;
        return true;
    }
    return false;
}

bool omi_link_tx_fsm_on_connected(struct omi_link_tx_fsm *fsm, uint8_t bt_err, uint32_t *out_gen)
{
    if (!fsm || bt_err != 0U) {
        return false;
    }
    if (fsm->state != OMI_LINK_ADVERTISING && fsm->state != OMI_LINK_IDLE) {
        return false;
    }
    fsm->generation = next_nonzero_gen(fsm->generation);
    fsm->state = OMI_LINK_CONNECTING;
    fsm->tx_in_flight = 0U;
    fsm->tx_open = true;
    if (out_gen) {
        *out_gen = fsm->generation;
    }
    return true;
}

bool omi_link_tx_fsm_on_ready(struct omi_link_tx_fsm *fsm, uint32_t generation)
{
    if (!fsm) {
        return false;
    }
    if (fsm->state != OMI_LINK_CONNECTING || fsm->generation != generation) {
        return false;
    }
    fsm->state = OMI_LINK_CONNECTED;
    return true;
}

bool omi_link_tx_fsm_on_disconnected(struct omi_link_tx_fsm *fsm)
{
    if (!fsm) {
        return false;
    }
    bool was_open = fsm->tx_open;
    fsm->generation = next_nonzero_gen(fsm->generation);
    fsm->tx_in_flight = 0U;
    fsm->tx_open = false;
    if (fsm->state == OMI_LINK_CONNECTING || fsm->state == OMI_LINK_CONNECTED) {
        fsm->state = OMI_LINK_ADVERTISING;
    }
    return was_open;
}

void omi_link_tx_fsm_on_stop(struct omi_link_tx_fsm *fsm)
{
    if (!fsm) {
        return;
    }
    fsm->generation = next_nonzero_gen(fsm->generation);
    fsm->tx_in_flight = 0U;
    fsm->tx_open = false;
    fsm->state = OMI_LINK_STOPPED;
}

int omi_link_tx_try_acquire(struct omi_link_tx_fsm *fsm, uint32_t *out_gen)
{
    if (!fsm || !fsm->tx_open) {
        return -ECONNRESET;
    }
    if (fsm->tx_in_flight >= fsm->tx_capacity) {
        return -EAGAIN;
    }
    fsm->tx_in_flight++;
    if (out_gen) {
        *out_gen = fsm->generation;
    }
    return 0;
}

bool omi_link_tx_release(struct omi_link_tx_fsm *fsm, uint32_t token_gen)
{
    if (!fsm || !fsm->tx_open || token_gen != fsm->generation) {
        return false;
    }
    if (fsm->tx_in_flight == 0U) {
        return false;
    }
    fsm->tx_in_flight--;
    return true;
}

bool omi_link_tx_is_open(const struct omi_link_tx_fsm *fsm)
{
    return fsm && fsm->tx_open;
}
