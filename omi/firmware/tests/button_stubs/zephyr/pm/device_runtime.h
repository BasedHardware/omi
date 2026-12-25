#ifndef OMI_BTN_STUB_PM_DEVICE_RUNTIME_H
#define OMI_BTN_STUB_PM_DEVICE_RUNTIME_H

#include <zephyr/device.h>

int pm_device_runtime_get(const struct device *dev);
int pm_device_runtime_put(const struct device *dev);

#endif
