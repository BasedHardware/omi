# SCA-9435 phone Listen reconnect observations

Go listend records optional [phone reconnect reports](../observability.md#phone-listen-reconnect-timing)
after upgrade on both relay and direct batch paths. Phones without a report
and servers without the parser continue to use the existing transport.
