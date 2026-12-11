# Action items parity registration

The captain registers `action-items` with case-only mounting so other
factories cannot consume the case's seeded IDs. Run
`./scripts/with-postgres.sh make parity UNIT=action-items` to use real
Postgres queue admission. Effects worker wiring remains tracked by the
action-items lane.
