#include "source/lib/core/config.h"

_Static_assert(CODEC_OPUS_BITRATE == EXPECT_RATE, "unexpected Opus bitrate");
_Static_assert(CODEC_OPUS_COMPLEXITY == 3, "bench must keep production complexity");
