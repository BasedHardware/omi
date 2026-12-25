# Host tests for the DevKit start-up. They compile the production sources
# against fake_zephyr.h; every SDK header name resolves to that one file.
CC ?= cc
BUILD_DIR ?= /tmp/omi-devkit-host
CFLAGS = -std=gnu11 -O1 -g -Wall -Wno-incompatible-pointer-types -Wno-unused-function -Wno-unused-variable \
 -Wno-unused-but-set-variable -Wno-type-limits -Wno-implicit-function-declaration -fsanitize=address,undefined -fno-sanitize-recover=all
CPPFLAGS = -I$(BUILD_DIR)/sdk -I. -I../src
SDK_HEADERS = ff.h haly/nrfy_gpio.h zephyr/bluetooth/bluetooth.h zephyr/bluetooth/gatt.h zephyr/bluetooth/l2cap.h \
 zephyr/bluetooth/services/bas.h zephyr/bluetooth/uuid.h zephyr/device.h zephyr/drivers/gpio.h \
 zephyr/drivers/sensor.h zephyr/fs/fs.h zephyr/fs/fs_sys.h zephyr/kernel.h zephyr/logging/log.h \
 zephyr/pm/device.h zephyr/storage/disk_access.h zephyr/sys/atomic.h zephyr/sys/check.h
.PHONY: test
test:
	@for h in $(SDK_HEADERS); do mkdir -p $(BUILD_DIR)/sdk/$$(dirname $$h) && \
		echo '#include "fake_zephyr.h"' > $(BUILD_DIR)/sdk/$$h || exit 1; done
	$(CC) $(CPPFLAGS) $(CFLAGS) test_boot.c -o $(BUILD_DIR)/test_boot
	$(BUILD_DIR)/test_boot
	$(CC) $(CPPFLAGS) $(CFLAGS) test_storage.c -o $(BUILD_DIR)/test_storage
	$(BUILD_DIR)/test_storage
