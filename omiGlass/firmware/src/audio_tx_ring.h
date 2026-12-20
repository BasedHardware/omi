#ifndef OMIGLASS_AUDIO_TX_RING_H
#define OMIGLASS_AUDIO_TX_RING_H

#include <stddef.h>

/* write == read means empty, so a frame may fill at most size - used - 1 bytes. */
static inline int audio_tx_can_write(size_t write, size_t read, size_t packet, size_t size)
{
    size_t used;
    if (size == 0 || packet == 0 || packet >= size || write >= size || read >= size) {
        return 0;
    }
    used = (write >= read) ? (write - read) : (size - read + write);
    return packet < (size - used);
}

#endif
