#include "battery_soc.h"

#include "battery_guard.h"

static int clamp(int n, int lo, int hi)
{
    return n < lo ? lo : n > hi ? hi : n;
}

bool battery_external_power(int vin, int chg)
{
    /* Either positive witness protects docked precharge, including settling VIN. */
    return vin > 0 || chg == 0;
}

uint8_t battery_curve_percent(int mv)
{
    /* GETTOP usable capacity with 12% of cell capacity reserved below 3.50 V. */
    static const uint8_t percent[] = {0, 11, 30, 45, 60, 75, 89, 100};
    int offset = clamp(mv - BATTERY_CRITICAL_MV, 0, 700);
    int i = offset / 100;
    if (i == 7) {
        return 100;
    }
    return percent[i] + ((percent[i + 1] - percent[i]) * (offset % 100) + 50) / 100;
}

static enum battery_phase phase_for(const struct battery_soc *s, int mv, int vin, int chg, int64_t stable_ms)
{
    if (vin == 0 || (vin < 0 && chg != 0)) {
        return BATTERY_DISCHARGING;
    }
    if (chg == 0) {
        return BATTERY_CHARGING;
    }
    /* /CHG also floats during sleep, OVP and subsequent recharge. Require
     * near-regulation cell voltage and debounced VIN+/CHG evidence for full. */
    int threshold = s->phase == BATTERY_CHARGE_COMPLETE ? 4100 : 4150;
    return chg > 0 && stable_ms >= 1000 && mv >= threshold ? BATTERY_CHARGE_COMPLETE : BATTERY_DOCK_IDLE;
}

uint8_t battery_soc_update(struct battery_soc *s, uint16_t mv, int vin, int chg, int64_t stable_ms, int64_t now)
{
    enum battery_phase phase = phase_for(s, mv, vin, chg, stable_ms);
    int percent;
    if (phase == BATTERY_DISCHARGING) {
        if (!s->initialized || s->phase != phase) {
            s->filtered_mv = mv;
            s->recent_mv[0] = s->recent_mv[1] = mv;
        } else {
            int a = s->recent_mv[0], b = s->recent_mv[1];
            int median = clamp(mv, a < b ? a : b, a < b ? b : a);
            s->recent_mv[0] = b;
            s->recent_mv[1] = mv;
            /* Median rejects a single excursion; symmetric slew converges to
             * a sustained change, including a recovery under lighter load. */
            s->filtered_mv += clamp(median - s->filtered_mv, -25, 25);
        }
        percent = battery_curve_percent(s->filtered_mv);
    } else if (phase == BATTERY_CHARGE_COMPLETE) {
        percent = 100;
    } else if (phase == BATTERY_DOCK_IDLE) {
        percent = clamp(battery_curve_percent(mv), 0, 99);
        if (mv >= 4150 && s->phase == BATTERY_CHARGING && percent < s->percent) {
            percent = s->percent;
        }
    } else {
        bool continuing = s->initialized && s->phase == phase;
        if (!continuing) {
            s->lift_mv = 100;
            if (s->initialized && s->phase == BATTERY_DISCHARGING && now - s->sampled_ms <= 15000) {
                s->lift_mv = clamp((int) mv - s->recent_mv[1], 40, 180);
            }
        }
        percent = battery_curve_percent((int) mv - s->lift_mv);
        if (mv >= 4150) {
            /* Reduce modeled polarization as the terminal approaches float.
             * Avoid a discontinuity at CC/CV entry; the remaining time term
             * reflects taper while terminal voltage is almost constant. */
            int taper = clamp(mv - 4150, 0, 50);
            percent = battery_curve_percent((int) mv - s->lift_mv + s->lift_mv * taper / 100);
            if (!continuing || s->cv_start_ms < 0) {
                s->cv_start_ms = now;
                s->cv_start_percent = continuing && s->percent > percent ? s->percent : percent;
            }
            /* Estimate taper only during observed CV; never synthesize termination. */
            int64_t steps = (now - s->cv_start_ms) / 120000;
            int ramp = s->cv_start_percent + (steps > 100 ? 100 : (int) steps);
            if (ramp > percent) {
                percent = ramp;
            }
        } else {
            s->cv_start_ms = -1;
        }
        if (continuing && s->percent > percent) {
            percent = s->percent;
        }
        percent = clamp(percent, 0, 99);
    }
    if (phase != BATTERY_CHARGING) {
        s->cv_start_ms = -1;
    }
    s->initialized = true;
    s->sampled_ms = now;
    s->percent = percent;
    s->phase = phase;
    return percent;
}
