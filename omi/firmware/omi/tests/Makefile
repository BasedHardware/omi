CC ?= cc
# -iquote, not -I: src/lib/core/features.h must not shadow the C library's
# <features.h>, which glibc's own headers include.
CFLAGS ?= -std=c99 -Wall -Wextra -Werror -iquote ../src/lib/core
SD_CFLAGS ?= -std=c99 -Wall -Wextra -Werror -Istubs -iquote ../src -iquote ../src/lib/core -Wno-unused-parameter -Wno-unused-variable
STUB_HEADERS := $(wildcard stubs/*.h stubs/*/*.h stubs/*/*/*.h stubs/*/*/*/*.h)
CUSTODY_SRC := ../src/lib/core/custody.c ../src/lib/core/custody.h

test_custody: test_custody.c $(CUSTODY_SRC)
	$(CC) $(CFLAGS) -o $@ test_custody.c ../src/lib/core/custody.c

test_sd_card: test_sd_card.c ../src/sd_card.c ../src/lib/core/sd_power_fsm.c $(CUSTODY_SRC) $(STUB_HEADERS)
	$(CC) $(SD_CFLAGS) -o $@ test_sd_card.c ../src/lib/core/custody.c ../src/lib/core/sd_power_fsm.c

test_storage: test_storage.c ../src/lib/core/storage.c $(CUSTODY_SRC) $(STUB_HEADERS)
	$(CC) $(SD_CFLAGS) -o $@ test_storage.c ../src/lib/core/custody.c

test_ever_synced_time: host/ever_synced_time_test.c ../src/settings.c ../src/rtc.c ../src/lib/core/settings.h ../src/rtc.h ../src/lib/core/custody.h settings_stubs/zephyr/kernel.h settings_stubs/zephyr/sys/atomic.h
	$(CC) -std=c11 -Wall -Wextra -Werror -fsanitize=undefined -fno-sanitize-recover=all -Isettings_stubs -iquote ../src -iquote ../src/lib/core -Wno-unused-parameter -Wno-unused-variable -o $@ host/ever_synced_time_test.c

test_devkit_sd_append:
	python3 ../../devkit/tests/test_sd_append.py

run: test_devkit_sd_append test_custody test_sd_card test_storage test_ever_synced_time
	./test_custody
	./test_sd_card
	./test_storage
	./test_ever_synced_time

clean:
	rm -f test_custody test_sd_card test_storage test_ever_synced_time

.PHONY: run clean test_devkit_sd_append
