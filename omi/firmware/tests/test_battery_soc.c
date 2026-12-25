#include <assert.h>
#include <stdio.h>

#include "../omi/src/lib/core/battery_soc.h"

int main(void)
{
    int expected[] = {0, 11, 30, 45, 60, 75, 89, 100};
    for (int i = 0; i < 8; i++)
        assert(battery_curve_percent(3500 + i * 100) == expected[i]);
    for (int mv = 2800; mv < 4400; mv++)
        assert(battery_curve_percent(mv) <= battery_curve_percent(mv + 1));
    assert(battery_curve_percent(3550) == 6 && battery_curve_percent(3200) == 0);
    struct battery_soc s = {0};
    assert(battery_soc_update(&s, 3800, 0, 1, 0, 0) == 45);
    assert(battery_soc_update(&s, 3300, 0, 1, 0, 5000) == 45);
    assert(battery_soc_update(&s, 3800, 0, 1, 0, 10000) == 45);
    for (int i = 0; i < 20; i++)
        battery_soc_update(&s, 3600, 0, 1, 0, 20000 + i * 5000);
    assert(s.percent == 11);
    for (int i = 0; i < 20; i++)
        battery_soc_update(&s, 3800, 0, 1, 0, 120000 + i * 5000);
    assert(s.percent == 45);
    assert(battery_soc_update(&s, 3920, 1, 0, 0, 220000) == 45 && s.lift_mv == 120);
    int a = battery_soc_update(&s, 4040, 1, 0, 5000, 225000);
    assert(a > 45 && battery_soc_update(&s, 3960, 1, 0, 8000, 228000) == a);
    a = battery_soc_update(&s, 4150, 1, 0, 9000, 229000);
    assert(battery_soc_update(&s, 4150, 1, 0, 129000, 349000) == a + 1);
    assert(battery_soc_update(&s, 4200, 1, 0, 5000000, 5250000) == 99);
    assert(battery_soc_update(&s, 4200, 1, 1, 500, 5250500) == 99 && s.phase == BATTERY_DOCK_IDLE);
    assert(battery_soc_update(&s, 4190, 1, 1, 1200, 5251200) == 100 && s.phase == BATTERY_CHARGE_COMPLETE);
    assert(battery_soc_update(&s, 4130, 1, 1, 6200, 5256200) == 100);
    assert(battery_soc_update(&s, 3900, 1, 1, 16200, 5266200) == 60 && s.phase == BATTERY_DOCK_IDLE);
    assert(battery_soc_update(&s, 3800, 0, 1, 0, 5270000) == 45);
    assert(battery_soc_update(&s, 4050, 1, 0, 0, 5300000) < 100 && s.lift_mv == 100);
    for (int i = 0; i < 2; i++) {
        battery_soc_update(&s, 3800, 0, 1, 0, 5400000 + i * 20000);
        battery_soc_update(&s, i ? 4020 : 3810, 1, 0, 0, 5405000 + i * 20000);
        assert(s.lift_mv == (i ? 180 : 40));
    }
    struct battery_soc boot = {0};
    assert(battery_soc_update(&boot, 4200, -1, 0, 5000, 9000) < 100 && boot.lift_mv == 100);
    assert(battery_soc_update(&boot, 4200, 1, -1, 5000, 14000) < 100);
    assert(battery_soc_update(&boot, 3900, -1, 1, 5000, 19000) == 60 && boot.phase == BATTERY_DISCHARGING);
    puts("GETTOP anchors, transient rejection, recovery, charger, lift, CV, termination and GPIO fallback passed");
}
