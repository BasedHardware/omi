#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "../omi/src/lib/core/button_fsm.h"
#include "../omi/src/lib/core/link_tx_fsm.h"
#include "../omi/src/lib/core/mic_aad_fsm.h"
#include "../omi/src/lib/core/sd_power_fsm.h"
#include "../omi/src/lib/core/watchdog_supervisor.h"

static void test_link_tx_fsm(void)
{
    /* Capacity must stay strictly below MIN(conn_tx_max, acl_tx_count) - reserved. */
    assert(omi_link_tx_compute_capacity(20, 10, 2) == 8);
    assert(omi_link_tx_compute_capacity(10, 20, 2) == 8);
    assert(omi_link_tx_compute_capacity(2, 2, 2) == 1);
    assert(omi_link_tx_compute_capacity(1, 10, 2) == 1);

    struct omi_link_tx_fsm fsm;
    omi_link_tx_fsm_init(&fsm, omi_link_tx_compute_capacity(20, 10, 2));
    assert(fsm.state == OMI_LINK_IDLE);
    assert(!omi_link_tx_is_open(&fsm));
    assert(omi_link_tx_try_acquire(&fsm, NULL) == -ECONNRESET);

    /* Advertising -> rejected failed connect must NOT open TX or change state. */
    assert(omi_link_tx_fsm_on_adv_started(&fsm));
    assert(fsm.state == OMI_LINK_ADVERTISING);
    uint32_t gen = 0;
    assert(!omi_link_tx_fsm_on_connected(&fsm, 0x08, &gen));
    assert(fsm.state == OMI_LINK_ADVERTISING);
    assert(!omi_link_tx_is_open(&fsm));

    /* Clean connect opens TX gate with capacity 8. */
    assert(omi_link_tx_fsm_on_connected(&fsm, 0, &gen));
    assert(fsm.state == OMI_LINK_CONNECTING);
    assert(gen != 0U);
    assert(omi_link_tx_is_open(&fsm));

    /* Duplicate connected callback while already connected is rejected. */
    assert(!omi_link_tx_fsm_on_connected(&fsm, 0, NULL));

    /* Fill all 8 permits; 9th returns -EAGAIN (never overflows ACL pool). */
    uint32_t tokens[8];
    for (int i = 0; i < 8; i++) {
        assert(omi_link_tx_try_acquire(&fsm, &tokens[i]) == 0);
        assert(tokens[i] == gen);
    }
    assert(omi_link_tx_try_acquire(&fsm, NULL) == -EAGAIN);

    /* Promote to CONNECTED with matching generation. */
    assert(!omi_link_tx_fsm_on_ready(&fsm, gen + 1));
    assert(omi_link_tx_fsm_on_ready(&fsm, gen));
    assert(fsm.state == OMI_LINK_CONNECTED);

    /* Disconnect closes gate, bumps generation, returns to ADVERTISING. */
    assert(omi_link_tx_fsm_on_disconnected(&fsm));
    assert(fsm.state == OMI_LINK_ADVERTISING);
    assert(!omi_link_tx_is_open(&fsm));
    assert(omi_link_tx_try_acquire(&fsm, NULL) == -ECONNRESET);

    /* Reconnect gets a fresh generation; late callbacks from old generation are ignored! */
    uint32_t gen2 = 0;
    assert(omi_link_tx_fsm_on_connected(&fsm, 0, &gen2));
    assert(gen2 != gen);
    uint32_t tok2 = 0;
    assert(omi_link_tx_try_acquire(&fsm, &tok2) == 0);
    assert(fsm.tx_in_flight == 1);
    assert(!omi_link_tx_release(&fsm, tokens[0])); /* stale callback ignored */
    assert(fsm.tx_in_flight == 1);
    assert(omi_link_tx_release(&fsm, tok2)); /* current callback succeeds */
    assert(fsm.tx_in_flight == 0);

    /* Stop enters terminal STOPPED; disconnect does not revert to ADVERTISING. */
    omi_link_tx_fsm_on_stop(&fsm);
    assert(fsm.state == OMI_LINK_STOPPED);
    assert(!omi_link_tx_is_open(&fsm));
    assert(!omi_link_tx_fsm_on_disconnected(&fsm));
    assert(fsm.state == OMI_LINK_STOPPED);
    assert(!omi_link_tx_fsm_on_connected(&fsm, 0, NULL));
}

static void test_sd_power_fsm(void)
{
    struct omi_sd_power_fsm fsm;
    omi_sd_power_fsm_init(&fsm);
    assert(fsm.state == OMI_SD_BOOTING);
    assert(omi_sd_power_can_mount(&fsm));
    assert(!omi_sd_power_accepts_writes(&fsm));

    /* Mount succeeds -> MOUNTED. */
    assert(omi_sd_power_on_mount_ok(&fsm) == OMI_SD_ACT_NONE);
    assert(fsm.state == OMI_SD_MOUNTED);
    assert(omi_sd_power_accepts_writes(&fsm));

    /* AAD sleep during BOOTING reconciles to POWER_OFF as soon as boot mount finishes. */
    struct omi_sd_power_fsm boot_fsm;
    omi_sd_power_fsm_init(&boot_fsm);
    assert(omi_sd_power_on_mic_sleep_changed(&boot_fsm, true) == OMI_SD_ACT_NONE);
    assert(omi_sd_power_on_mount_ok(&boot_fsm) == OMI_SD_ACT_POWER_OFF);
    assert(boot_fsm.state == OMI_SD_MOUNTED);

    /* While BLE connected, mic AAD sleep must NOT power off SD. */
    assert(omi_sd_power_on_ble_changed(&fsm, true) == OMI_SD_ACT_NONE);
    assert(omi_sd_power_on_mic_sleep_changed(&fsm, true) == OMI_SD_ACT_NONE);
    assert(!omi_sd_power_should_sleep(&fsm, false));

    /* BLE disconnect while mic already asleep DOES request POWER_OFF (fixes TOCTOU race). */
    assert(omi_sd_power_on_ble_changed(&fsm, false) == OMI_SD_ACT_POWER_OFF);
    /* Pending writes hold off sleep until drained. */
    assert(!omi_sd_power_should_sleep(&fsm, true));
    assert(omi_sd_power_should_sleep(&fsm, false));
    assert(omi_sd_power_on_idle_off_done(&fsm) == OMI_SD_ACT_NONE);
    assert(fsm.state == OMI_SD_IDLE_OFF);

    /* BLE connect while idle-off transitions to REMOUNTING and requests POWER_ON. */
    assert(omi_sd_power_on_ble_changed(&fsm, true) == OMI_SD_ACT_POWER_ON);
    assert(fsm.state == OMI_SD_REMOUNTING);
    assert(omi_sd_power_accepts_writes(&fsm));
    /* A transient remount failure returns to IDLE_OFF while still wanting ON so
     * worker retries and offline writes keep queueing until mount recovers. */
    omi_sd_power_on_mount_failed(&fsm);
    assert(fsm.state == OMI_SD_IDLE_OFF);
    assert(omi_sd_power_wants_on(&fsm));
    assert(omi_sd_power_accepts_writes(&fsm));
    assert(omi_sd_power_on_ble_changed(&fsm, true) == OMI_SD_ACT_POWER_ON);
    assert(fsm.state == OMI_SD_REMOUNTING);
    assert(omi_sd_power_on_mount_ok(&fsm) == OMI_SD_ACT_NONE);
    assert(fsm.state == OMI_SD_MOUNTED);

    /* BLE connecting DURING blocking sd_unmount() immediately requests remount on idle_off_done. */
    assert(omi_sd_power_on_ble_changed(&fsm, false) == OMI_SD_ACT_POWER_OFF);
    assert(omi_sd_power_on_ble_changed(&fsm, true) == OMI_SD_ACT_NONE); /* still MOUNTED mid-unmount */
    assert(omi_sd_power_on_idle_off_done(&fsm) == OMI_SD_ACT_POWER_ON);
    assert(fsm.state == OMI_SD_REMOUNTING);
    assert(omi_sd_power_on_mount_ok(&fsm) == OMI_SD_ACT_NONE);
    assert(fsm.state == OMI_SD_MOUNTED);

    /* Shutdown is terminal: no later BLE connect, mic wake, or mount can re-enable SD. */
    omi_sd_power_on_shutdown(&fsm);
    assert(fsm.state == OMI_SD_SHUTDOWN);
    assert(!omi_sd_power_can_mount(&fsm));
    assert(!omi_sd_power_accepts_writes(&fsm));
    assert(omi_sd_power_on_ble_changed(&fsm, true) == OMI_SD_ACT_NONE);
    assert(omi_sd_power_on_mic_sleep_changed(&fsm, false) == OMI_SD_ACT_NONE);
    assert(omi_sd_power_on_mount_ok(&fsm) == OMI_SD_ACT_NONE);
    assert(fsm.state == OMI_SD_SHUTDOWN);
}

/* #27239: WAKE high at every entry with no voice -> AAD off for a while, then retried. */
static void test_mic_aad_false_wake_limit(void)
{
    const uint32_t retry = 1800000; /* 30 min */
    struct omi_mic_aad_fsm fsm;
    omi_mic_aad_fsm_init(&fsm, 10000, 60000, 2, retry, 0);
    assert(omi_mic_aad_on_started(&fsm, 0));

    /* One false wake, then real voice: streak resets, AAD stays allowed. */
    assert(omi_mic_aad_begin_sleep(&fsm, false, 10000));
    assert(omi_mic_aad_finish_sleep(&fsm, true, 10000));
    assert(omi_mic_aad_begin_wake(&fsm));
    assert(omi_mic_aad_finish_wake(&fsm, true, 10100));
    assert(!omi_mic_aad_on_audio_window(&fsm, true, false, 11000));
    assert(fsm.aad_off_until_ms == 0);

    /* Two false wakes in a row with only silence between them. */
    assert(omi_mic_aad_begin_sleep(&fsm, false, 21000));
    assert(omi_mic_aad_finish_sleep(&fsm, true, 21000));
    assert(fsm.aad_off_until_ms == 0);
    assert(omi_mic_aad_begin_wake(&fsm));
    assert(omi_mic_aad_finish_wake(&fsm, true, 21100));
    assert(!omi_mic_aad_on_audio_window(&fsm, false, false, 30000));
    assert(omi_mic_aad_begin_sleep(&fsm, false, 41200));
    assert(omi_mic_aad_finish_sleep(&fsm, true, 41200));
    assert(fsm.aad_off_until_ms == 41200 + (int64_t) retry);

    /* No AAD sleep for the whole retry window, however quiet it is. */
    assert(omi_mic_aad_begin_wake(&fsm));
    assert(omi_mic_aad_finish_wake(&fsm, true, 41300));
    int64_t last_off = 41200 + (int64_t) retry - 1;
    assert(!omi_mic_aad_on_audio_window(&fsm, false, false, last_off));
    assert(!omi_mic_aad_begin_sleep(&fsm, false, last_off));

    /* After the window AAD gets one more try; a false wake turns it off again. */
    int64_t t = 41200 + (int64_t) retry;
    assert(omi_mic_aad_on_audio_window(&fsm, false, false, t));
    assert(omi_mic_aad_begin_sleep(&fsm, false, t));
    assert(omi_mic_aad_finish_sleep(&fsm, true, t));
    assert(fsm.aad_off_until_ms == t + (int64_t) retry);

    /* A limit of 0 never turns AAD off, it only backs off. */
    omi_mic_aad_fsm_init(&fsm, 10000, 60000, 0, retry, 0);
    assert(omi_mic_aad_on_started(&fsm, 0));
    for (int i = 0; i < 10; i++) {
        int64_t ti = (int64_t) (i + 1) * 100000;
        assert(omi_mic_aad_begin_sleep(&fsm, false, ti));
        assert(omi_mic_aad_finish_sleep(&fsm, true, ti));
        assert(omi_mic_aad_begin_wake(&fsm));
        assert(omi_mic_aad_finish_wake(&fsm, true, ti));
    }
    assert(fsm.aad_off_until_ms == 0);
}

static void test_mic_aad_fsm(void)
{
    struct omi_mic_aad_fsm fsm;
    omi_mic_aad_fsm_init(&fsm, 10000, 60000, 0, 0, 1000);
    assert(fsm.state == OMI_MIC_OFF);
    assert(omi_mic_aad_on_started(&fsm, 1000));
    assert(omi_mic_aad_is_active(&fsm));

    /* Sync active suppresses sleep even after hold expires. */
    assert(!omi_mic_aad_on_audio_window(&fsm, false, true, 20000));
    assert(!omi_mic_aad_begin_sleep(&fsm, true, 20000));

    /* Silence for 10 s without sync requests sleep. */
    assert(omi_mic_aad_on_audio_window(&fsm, false, false, 11000));
    /* Speech onset right before begin_sleep cancels sleep entry! */
    assert(!omi_mic_aad_on_audio_window(&fsm, true, false, 11100));
    assert(!omi_mic_aad_begin_sleep(&fsm, false, 11150));

    /* Quiet again -> enter AAD -> immediate WAKE high doubles backoff (10s -> 20s). */
    assert(omi_mic_aad_begin_sleep(&fsm, false, 21100));
    assert(fsm.state == OMI_MIC_ENTERING_AAD);
    assert(omi_mic_aad_finish_sleep(&fsm, true, 21100));
    assert(omi_mic_aad_is_sleeping(&fsm));
    assert(fsm.current_hold_ms == 20000);
    assert(fsm.immediate_wake_streak == 1);

    /* Wake: if dmic_trigger(START) fails, stays in WAKING so retry can succeed. */
    assert(omi_mic_aad_begin_wake(&fsm));
    assert(fsm.state == OMI_MIC_WAKING);
    assert(!omi_mic_aad_finish_wake(&fsm, false, 22000));
    assert(fsm.state == OMI_MIC_WAKING);
    assert(omi_mic_aad_finish_wake(&fsm, true, 22050));
    assert(omi_mic_aad_is_active(&fsm));

    /* Backoff caps at max_hold_ms (60s) and resets on real voice. */
    assert(!omi_mic_aad_begin_sleep(&fsm, false, 35000)); /* 13s < 20s backed-off hold */
    assert(omi_mic_aad_begin_sleep(&fsm, false, 43000));  /* 21s >= 20s */
    assert(omi_mic_aad_finish_sleep(&fsm, true, 43000));  /* 20s -> 40s */
    assert(fsm.current_hold_ms == 40000);
    assert(omi_mic_aad_begin_wake(&fsm));
    assert(omi_mic_aad_finish_wake(&fsm, true, 43100));
    assert(!omi_mic_aad_on_audio_window(&fsm, true, false, 44000));
    assert(fsm.current_hold_ms == 10000);
    assert(fsm.immediate_wake_streak == 0);

    /* Stopping blocks sleep/wake transitions. */
    assert(omi_mic_aad_begin_stop(&fsm));
    assert(!omi_mic_aad_begin_sleep(&fsm, false, 999999));
    assert(!omi_mic_aad_begin_wake(&fsm));
    omi_mic_aad_finish_stop(&fsm);
    assert(fsm.state == OMI_MIC_OFF);
}

static void test_button_fsm(void)
{
    struct omi_button_fsm fsm;
    struct omi_button_fsm_config cfg = {
        .tap_max_ms = 300,
        .double_tap_window_ms = 600,
        .long_press_ms = 3000,
    };
    omi_button_fsm_init(&fsm, cfg);

    /* Single tap: press 80 ms, wait 600 ms -> SINGLE_TAP, then NO spurious RELEASE! */
    assert(omi_button_fsm_step(&fsm, true, 1000) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 1080) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 1500) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 1680) == OMI_BTN_EV_SINGLE_TAP);
    assert(omi_button_fsm_step(&fsm, false, 1720) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 2000) == OMI_BTN_EV_NONE);

    /* Double tap with 450 ms gap (previously broken by 300 ms cutoff!) -> DOUBLE_TAP. */
    assert(omi_button_fsm_step(&fsm, true, 3000) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 3100) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, true, 3550) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 3650) == OMI_BTN_EV_DOUBLE_TAP);
    assert(omi_button_fsm_step(&fsm, false, 3700) == OMI_BTN_EV_NONE);

    /* Delayed poll: second press arrives AFTER 600 ms window -> SINGLE_TAP + new press, NOT DOUBLE_TAP. */
    assert(omi_button_fsm_step(&fsm, true, 4000) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 4080) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, true, 4800) == OMI_BTN_EV_SINGLE_TAP);
    assert(omi_button_fsm_step(&fsm, false, 4880) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 5480) == OMI_BTN_EV_SINGLE_TAP);

    /* Medium hold (500 ms) -> RELEASE only on release. */
    assert(omi_button_fsm_step(&fsm, true, 6000) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, true, 6400) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 6500) == OMI_BTN_EV_RELEASE);

    /* Long press (3000 ms) -> fires LONG_PRESS exactly once, RELEASE on release. */
    assert(omi_button_fsm_step(&fsm, true, 10000) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, true, 12999) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, true, 13000) == OMI_BTN_EV_LONG_PRESS);
    assert(omi_button_fsm_step(&fsm, true, 14000) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 14100) == OMI_BTN_EV_RELEASE);
}

/* Steps a held level every 40 ms (the button.c sample rate) over [from, to). */
static void assert_held_quiet(struct omi_button_fsm *fsm, bool pressed, int64_t from, int64_t to)
{
    for (int64_t t = from; t < to; t += 40) {
        assert(omi_button_fsm_step(fsm, pressed, t) == OMI_BTN_EV_NONE);
    }
}

static void test_button_fsm_boot_held(void)
{
    struct omi_button_fsm fsm;
    struct omi_button_fsm_config cfg = {
        .tap_max_ms = 300,
        .double_tap_window_ms = 600,
        .long_press_ms = 3000,
    };

    /* Not held at init: ignore_until_release is never called, a press counts. */
    omi_button_fsm_init(&fsm, cfg);
    assert(fsm.state == OMI_BTN_IDLE);
    assert_held_quiet(&fsm, true, 0, 3000);
    assert(omi_button_fsm_step(&fsm, true, 3000) == OMI_BTN_EV_LONG_PRESS);

    /* Held at init for 12+ s: no LONG_PRESS (no power-off), and its release
     * emits nothing either (no RELEASE, no tap). */
    omi_button_fsm_init(&fsm, cfg);
    omi_button_fsm_ignore_until_release(&fsm);
    assert(fsm.state == OMI_BTN_WAIT_RELEASE);
    assert_held_quiet(&fsm, true, 0, 12500);
    assert(omi_button_fsm_step(&fsm, false, 12500) == OMI_BTN_EV_NONE);
    assert(fsm.state == OMI_BTN_IDLE);
    assert_held_quiet(&fsm, false, 12540, 14000);

    /* A short boot hold (under tap_max) released at once is not a tap either. */
    omi_button_fsm_init(&fsm, cfg);
    omi_button_fsm_ignore_until_release(&fsm);
    assert(omi_button_fsm_step(&fsm, true, 40) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 80) == OMI_BTN_EV_NONE);
    assert_held_quiet(&fsm, false, 120, 2000);

    /* After the boot hold is released, every gesture works as usual. Start
     * from a 12 s boot hold again. */
    omi_button_fsm_init(&fsm, cfg);
    omi_button_fsm_ignore_until_release(&fsm);
    assert_held_quiet(&fsm, true, 0, 12000);
    assert(omi_button_fsm_step(&fsm, false, 12000) == OMI_BTN_EV_NONE);

    /* Single tap (80 ms press) -> SINGLE_TAP once the 600 ms window ends. */
    assert(omi_button_fsm_step(&fsm, true, 13000) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 13080) == OMI_BTN_EV_NONE);
    assert_held_quiet(&fsm, false, 13120, 13680);
    assert(omi_button_fsm_step(&fsm, false, 13680) == OMI_BTN_EV_SINGLE_TAP);

    /* Double tap -> DOUBLE_TAP. */
    assert(omi_button_fsm_step(&fsm, true, 15000) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 15100) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, true, 15550) == OMI_BTN_EV_NONE);
    assert(omi_button_fsm_step(&fsm, false, 15650) == OMI_BTN_EV_DOUBLE_TAP);

    /* Hold >= 300 ms -> RELEASE (app value 5) on release. */
    assert(omi_button_fsm_step(&fsm, true, 17000) == OMI_BTN_EV_NONE);
    assert_held_quiet(&fsm, true, 17040, 17400);
    assert(omi_button_fsm_step(&fsm, false, 17400) == OMI_BTN_EV_RELEASE);

    /* 3 s long press -> LONG_PRESS exactly once, RELEASE on release. */
    assert(omi_button_fsm_step(&fsm, true, 20000) == OMI_BTN_EV_NONE);
    assert_held_quiet(&fsm, true, 20040, 23000);
    assert(omi_button_fsm_step(&fsm, true, 23000) == OMI_BTN_EV_LONG_PRESS);
    assert_held_quiet(&fsm, true, 23040, 24000);
    assert(omi_button_fsm_step(&fsm, false, 24000) == OMI_BTN_EV_RELEASE);
}

static void test_watchdog_supervisor(void)
{
    struct omi_wdog_supervisor sup;
    omi_wdog_sup_init(&sup);
    omi_wdog_sup_register(&sup, OMI_WDOG_SUBSYS_SYSWORKQ, 15000, 1000);
    omi_wdog_sup_register(&sup, OMI_WDOG_SUBSYS_PUSHER, 15000, 1000);
    omi_wdog_sup_register(&sup, OMI_WDOG_SUBSYS_SD_WORKER, 25000, 1000);

    enum omi_wdog_subsys failed = OMI_WDOG_SUBSYS_COUNT;
    assert(omi_wdog_sup_check(&sup, 16000, &failed));

    /* Pusher misses beat while sysworkq and sd_worker stay alive -> fails check! */
    omi_wdog_sup_beat(&sup, OMI_WDOG_SUBSYS_SYSWORKQ, 16000);
    omi_wdog_sup_beat(&sup, OMI_WDOG_SUBSYS_SD_WORKER, 16000);
    assert(!omi_wdog_sup_check(&sup, 16001, &failed));
    assert(failed == OMI_WDOG_SUBSYS_PUSHER);

    /* A fresh beat recovers the slot. */
    omi_wdog_sup_beat(&sup, OMI_WDOG_SUBSYS_PUSHER, 16010);
    assert(omi_wdog_sup_check(&sup, 16010, &failed));

    /* Paused slot does not expire; resuming refreshes its beat. */
    omi_wdog_sup_pause(&sup, OMI_WDOG_SUBSYS_SD_WORKER);
    omi_wdog_sup_beat(&sup, OMI_WDOG_SUBSYS_SYSWORKQ, 50000);
    omi_wdog_sup_beat(&sup, OMI_WDOG_SUBSYS_PUSHER, 50000);
    assert(omi_wdog_sup_check(&sup, 50000, &failed));
    omi_wdog_sup_resume(&sup, OMI_WDOG_SUBSYS_SD_WORKER, 50000);
    omi_wdog_sup_beat(&sup, OMI_WDOG_SUBSYS_SYSWORKQ, 70000);
    omi_wdog_sup_beat(&sup, OMI_WDOG_SUBSYS_PUSHER, 70000);
    assert(omi_wdog_sup_check(&sup, 75000, &failed));

    /* Shutdown bypass allows orderly power-off without premature WDT drop. */
    omi_wdog_sup_set_shutdown_bypass(&sup, true);
    assert(omi_wdog_sup_check(&sup, 999999, &failed));
}

int main(void)
{
    test_link_tx_fsm();
    test_sd_power_fsm();
    test_mic_aad_fsm();
    test_mic_aad_false_wake_limit();
    test_button_fsm();
    test_button_fsm_boot_held();
    test_watchdog_supervisor();
    puts("state machines: link_tx, sd_power, mic_aad, button, button_boot_held, watchdog_supervisor passed");
    return 0;
}
