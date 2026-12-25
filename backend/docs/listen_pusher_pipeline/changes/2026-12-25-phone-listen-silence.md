# SCA-9435 phone Listen silence experiment

Go listend measures [reconnect timing](../observability.md#phone-listen-reconnect-timing)
at both relay and direct batch ingress. Its PodMonitoring endpoint scrapes all names.
Enable the Omi mobile-listen-silence rule with payload `{"enabled":true,"seconds":24}`
for a stable half-treatment split. Inactive or missing settings keep existing behavior.
Turn the rule off to roll back on subsequent connections. Check under5 closes before
expanding. Compare recovery distributions separately by OS, cause and measurement basis.
The phone adds no network probes. See the listend reconnect tests and Flutter
listen_reconnect and pure_socket_lifecycle tests for timing and transport coverage.
