#ifndef OMI_BATTERY_SOC_H
#define OMI_BATTERY_SOC_H

#include <stdbool.h>
#include <stdint.h>

enum battery_phase { BATTERY_DISCHARGING, BATTERY_CHARGING, BATTERY_DOCK_IDLE, BATTERY_CHARGE_COMPLETE };

struct battery_soc {
    enum battery_phase phase;
    bool initialized;
    uint8_t percent;
    uint16_t filtered_mv;
    uint16_t recent_mv[2];
    uint16_t lift_mv;
    int64_t sampled_ms;
    int64_t cv_start_ms;
    uint8_t cv_start_percent;
};

bool battery_external_power(int vin, int chg);
uint8_t battery_curve_percent(int mv);
uint8_t battery_soc_update(struct battery_soc *soc, uint16_t mv, int vin, int chg, int64_t stable_ms, int64_t now);

#endif
