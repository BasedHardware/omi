CC ?= cc
BUILD_DIR ?= $(if $(wildcard /Volumes/Ephemeral/scratch),/Volumes/Ephemeral/scratch,/tmp)/omi-safe-mode-host
CFLAGS = -pthread -std=c11 -O2 -Wall -Wextra -Werror
CPPFLAGS = -Istubs -I../omi/sim -DCONFIG_OMI_NATIVE_SIM=1 -DOMI_SAFE_MODE_HOST=1 \
 -DCONFIG_OMI_SAFE_MODE_BOOT_LIMIT=3 -DCONFIG_OMI_SAFE_MODE_GOOD_UPTIME_S=60 \
 -DCONFIG_OMI_WATCHDOG_TIMEOUT_MS=30000 -DCONFIG_BT_DIS_FW_REV_STR='"3.0.23"'
.DEFAULT_GOAL := test
.PHONY: test test-nrf7002-park
test-nrf7002-park:
	mkdir -p $(BUILD_DIR)
	$(CC) $(CFLAGS) -I../omi/tests/stubs -DTEST_NRF70=1 test_nrf7002_park.c -o $(BUILD_DIR)/test_nrf7002_park
	$(BUILD_DIR)/test_nrf7002_park
	$(CC) $(CFLAGS) -I../omi/tests/stubs -DTEST_NRF70=1 -DCONFIG_WIFI=1 test_nrf7002_park.c -o $(BUILD_DIR)/test_nrf7002_wifi
	$(BUILD_DIR)/test_nrf7002_wifi
	$(CC) $(CFLAGS) -I../omi/tests/stubs -DTEST_NRF70=0 test_nrf7002_park.c -o $(BUILD_DIR)/test_nrf7002_absent
	$(BUILD_DIR)/test_nrf7002_absent

test: test-nrf7002-park
	mkdir -p $(BUILD_DIR)
	$(CC) $(CFLAGS) test_end_checkpoint.c -o $(BUILD_DIR)/test_end_checkpoint
	$(BUILD_DIR)/test_end_checkpoint
	$(CC) $(CFLAGS) -fsanitize=undefined -fno-sanitize-recover=all test_state_machines.c \
		../omi/src/lib/core/link_tx_fsm.c ../omi/src/lib/core/sd_power_fsm.c \
		../omi/src/lib/core/mic_aad_fsm.c ../omi/src/lib/core/button_fsm.c \
		../omi/src/lib/core/watchdog_supervisor.c -o $(BUILD_DIR)/test_state_machines
	$(BUILD_DIR)/test_state_machines
	$(CC) $(CFLAGS) -fsanitize=undefined -fno-sanitize-recover=all -Wno-unused-function -Wno-unused-parameter -Wno-unused-variable \
		-Ibutton_stubs -I../omi/tests/stubs -iquote ../omi/src -iquote ../omi/src/lib/core \
		test_button_boot_held.c ../omi/src/lib/core/button_fsm.c -o $(BUILD_DIR)/test_button_boot_held
	$(BUILD_DIR)/test_button_boot_held
	$(CC) $(CFLAGS) -fsanitize=undefined -fno-sanitize-recover=all -Wno-unused-function -Wno-unused-parameter -Wno-unused-variable \
		-Ibutton_stubs -I../omi/tests/stubs -iquote ../omi/src -iquote ../omi/src/lib/core \
		test_button_tap_retry.c ../omi/src/lib/core/button_fsm.c -o $(BUILD_DIR)/test_button_tap_retry
	$(BUILD_DIR)/test_button_tap_retry
	$(CC) $(CPPFLAGS) $(CFLAGS) test_safe_mode.c -o $(BUILD_DIR)/test_safe_mode
	$(BUILD_DIR)/test_safe_mode
	$(CC) $(CPPFLAGS) $(CFLAGS) test_watchdog.c -o $(BUILD_DIR)/test_watchdog
	$(BUILD_DIR)/test_watchdog
	$(CC) $(CPPFLAGS) $(CFLAGS) test_dock_wake.c -o $(BUILD_DIR)/test_dock_wake
	$(BUILD_DIR)/test_dock_wake
	$(CC) $(CFLAGS) test_battery_guard.c -o $(BUILD_DIR)/test_battery_guard
	$(BUILD_DIR)/test_battery_guard
	$(CC) $(CFLAGS) test_battery_soc.c ../omi/src/lib/core/battery_soc.c -o $(BUILD_DIR)/test_battery_soc
	$(BUILD_DIR)/test_battery_soc
	TMPDIR=$(BUILD_DIR) bash ../omi/tests/battery/run.sh
	$(CC) $(CFLAGS) test_boot_identity.c ../omi/src/boot_identity.c -o $(BUILD_DIR)/test_boot_identity
	$(BUILD_DIR)/test_boot_identity
	$(CC) $(CPPFLAGS) $(CFLAGS) test_boot_identity_unsupported.c ../omi/src/boot_identity.c ../omi/src/boot_identity_zephyr.c -o $(BUILD_DIR)/test_boot_identity_unsupported
	$(BUILD_DIR)/test_boot_identity_unsupported
	python3 ../omi/sim/test_power_model.py
	$(CC) $(CFLAGS) -iquote ../omi/src/lib/core ../omi/src/lib/core/audio_packet_logic.c ../omi/tests/host/audio_packet_logic_test.c -o $(BUILD_DIR)/test_audio_packet_logic
	$(BUILD_DIR)/test_audio_packet_logic
	$(CC) $(CFLAGS) -fsanitize=undefined -fno-sanitize-recover=all -I../omi/tests/settings_stubs -iquote ../omi/src -iquote ../omi/src/lib/core -Wno-unused-parameter -Wno-unused-variable ../omi/tests/host/ever_synced_time_test.c -o $(BUILD_DIR)/test_ever_synced_time
	$(BUILD_DIR)/test_ever_synced_time
	$(CC) $(CPPFLAGS) $(CFLAGS) test_boot_telemetry.c ../omi/src/boot_telemetry_logic.c ../omi/src/diagnostics_packet.c -o $(BUILD_DIR)/test_boot_telemetry
	$(BUILD_DIR)/test_boot_telemetry
	$(CC) $(CFLAGS) -I../omi/src ../omi/tests/diagnostics_packet_test.c ../omi/src/diagnostics_packet.c -o $(BUILD_DIR)/test_diagnostics_packet
	$(BUILD_DIR)/test_diagnostics_packet
	TMPDIR=$(BUILD_DIR) python3 ../omi/tests/run_host_regressions.py
	python3 check_ota_slot_geometry.py
	python3 test_build_guard.py
	python3 test_rc_integration.py
	python3 -m unittest discover -s ../tools/cv1 -p test_startup_replay.py
	python3 ../tools/cv1/test_jig_gestures.py
	python3 ../scripts/ci/test_dev_ota.py
