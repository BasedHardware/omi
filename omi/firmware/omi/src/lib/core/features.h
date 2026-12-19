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
    /* Button events service 23BA7927 (press 4, release 5, power-off pending 6)
     * and the power-off hold setting 19B10018, issue #25872. Bit 12 is left to
     * the open claims listed in docs/gatt-map.md. */
    OMI_FEATURE_BUTTON_EVENTS = (1 << 13),
} omi_feature_t;

#endif // FEATURES_H
