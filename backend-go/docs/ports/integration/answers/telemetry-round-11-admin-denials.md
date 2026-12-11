# Telemetry admin denials

T11 uses the shared shell's auth-before-decoding order. T15 adopts the shell
string detail for the five existing 403 cases. Only their Go expectations
change. The Python structured errors remain in the recordings. Unauthenticated
requests still perform no reads, writes or effects.
