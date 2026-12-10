# Battery host regression

Run `bash omi/firmware/omi/tests/battery/run.sh` for the production GPIO monitor,
early-boot gate and BAS broadcast with host hardware doubles. Run
`make -C omi/firmware/tests` for these and the GETTOP curve, CC/CV,
termination, load recovery and cutoff policy tests. The GATT fields are documented
in [gatt-map.md](../../../docs/gatt-map.md).

Physical ADC scale, charger transitions and System OFF current require a CV1.
