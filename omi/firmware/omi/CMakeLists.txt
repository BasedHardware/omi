cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
enable_language(C ASM) # OPUS

project(omi)
zephyr_ld_options(-Wl,--wrap=nrfx_pdm_init)
include(cmake/safe-mode-build.cmake)
zephyr_linker_sources(SECTIONS src/safe_mode.ld)

file(GLOB app_sources
    src/main.c
    src/diagnostics.c
    src/diagnostics_packet.c
    src/boot_identity.c
    src/boot_identity_zephyr.c
    src/boot_telemetry.c
    src/boot_telemetry_logic.c
    src/safe_mode.c
    src/safe_mode_devices.c
    src/dock_wake.c
    src/mic.c
    src/battery.c
    src/battery_adc.c
    src/lib/core/battery_soc.c
    src/led.c
    src/haptic.c
    src/sd_card.c
    src/spi_flash.c
    src/settings.c
    src/feedback.c
    src/wdog_facade.c
    src/wdog_supervisor_zephyr.c
    src/rtc.c
    src/imu.c
)

if(CONFIG_OMI_ENABLE_T5838_AAD)
    # Hardware AAD is integrated into mic.c; t5838_aad.c is the low-level driver.
    list(APPEND app_sources src/t5838_aad.c)
endif()

if(CONFIG_BT_SETTINGS)
    # SAFE keeps Bluetooth (and encrypted recovery) when the settings backend
    # cannot mount: settings_fallback.c wraps the backend init. bond_store.c
    # reads bond records with error reporting and loads settings without the
    # stock NVS loader's pruning. transport.c compares a peer's stored key with
    # the host's through the pinned host's key layout (host/keys.h).
    list(APPEND app_sources src/settings_fallback.c src/bond_store.c)
    zephyr_ld_options(-Wl,--wrap=settings_backend_init)
    target_include_directories(app PRIVATE ${ZEPHYR_BASE}/subsys/bluetooth)
endif()

if(CONFIG_OMI_SDHC_SPI_CMD12_FIX)
    # Zephyr's SPI SD host driver with the CMD12 reply fix, built instead of the stock one.
    list(APPEND app_sources src/sdfix/sdhc_spi_cmd12_fix.c)
endif()
file(GLOB core_sources
    src/lib/core/config.h
    src/lib/core/codec.c
    src/lib/core/custody.c
    src/lib/core/link_tx_fsm.c
    src/lib/core/sd_power_fsm.c
    src/lib/core/mic_aad_fsm.c
    src/lib/core/button_fsm.c
    src/lib/core/watchdog_supervisor.c
    src/lib/core/transport.c
    src/lib/core/battery_guard.c
    src/lib/core/button.c
    src/lib/core/capture_mute.c
    src/lib/core/monitor.c
    src/lib/core/unit_id.c
)

if(CONFIG_OMI_ENABLE_OFFLINE_STORAGE)
    list(APPEND core_sources src/lib/core/storage.c)
endif()

target_sources(app PRIVATE ${core_sources} ${app_sources})
target_include_directories(app PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/src
    ${CMAKE_CURRENT_SOURCE_DIR}/src/lib/core
)

if(CONFIG_OMI_CODEC_OPUS)
    add_subdirectory(src/lib/core/lib/opus-1.2.1/)
    target_link_libraries(app PRIVATE opus_codec)
endif()
