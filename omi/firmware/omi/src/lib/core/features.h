#ifndef FEATURES_H
#define FEATURES_H

#include <stdint.h>

/**
 * @brief Defines the bitmask for available Omi features.
 */
typedef enum {
    OMI_FEATURE_SPEAKER = (1 << 0),
    OMI_FEATURE_ACCELEROMETER = (1 << 1),
    OMI_FEATURE_BUTTON = (1 << 2),
    OMI_FEATURE_BATTERY = (1 << 3),
    OMI_FEATURE_USB = (1 << 4),
    OMI_FEATURE_HAPTIC = (1 << 5),
    OMI_FEATURE_OFFLINE_STORAGE = (1 << 6),
    OMI_FEATURE_LED_DIMMING = (1 << 7),
    OMI_FEATURE_MIC_GAIN = (1 << 8),
    OMI_FEATURE_DEVICE_NAME = (1 << 9),
    OMI_FEATURE_CAPTURE_MUTE = (1 << 10),
    OMI_FEATURE_POWER_CONTROL = (1 << 11),
    /* Button press (4) / release (5) / power-off pending (6) events and the
     * writable power-off hold characteristic (23BA7926), issue #25872. */
    OMI_FEATURE_BUTTON_EVENTS = (1 << 12),
} omi_feature_t;

#endif // FEATURES_H
