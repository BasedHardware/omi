#include <assert.h>

#include "../omi/src/lib/core/end_checkpoint.h"

int main(void)
{
    struct capture_cursor cursor = {0};
    assert(capture_at_tap(&cursor, false) == 0);
    capture_pdm_request(&cursor, true); // initial software buffer request
    assert(capture_at_tap(&cursor, false) == 0);
    assert(capture_at_tap(&cursor, true) == 1); // ISR pending
    capture_pdm_request(&cursor, true);
    assert(capture_at_tap(&cursor, false) == 1); // tap inside the DMA frame
    assert(capture_at_tap(&cursor, true) == 2);
    capture_pdm_request(&cursor, false); // AAD sleep / STOP
    assert(capture_at_tap(&cursor, false) == 0);
    capture_pdm_request(&cursor, true);
    capture_pdm_request(&cursor, true);
    assert(capture_at_tap(&cursor, false) == 2);
    cursor.sequence = UINT32_MAX;
    assert(capture_at_tap(&cursor, true) == 1);
    assert(end_checkpoint_marker(false, 33) == 0);
    assert(end_checkpoint_marker(true, 33) == 0x10020);
    assert(end_checkpoint_marker(true, 0) == 0x1ffff);
    assert(end_checkpoint_marker(true, 1) == 0x10000);
}
