# Promote the listend relay without removing its route

The [offline planner](../../../../backend-go/deploy/listend/README.md) can now
advance the external share of new `/v4/listen` sockets from 1% to 25% to 100%.
Each step checks the previous map and keeps the original inverse. The chart
still defaults to zero replicas and zero edge audio.

[Route fixtures](../../../tests/unit/test_urlmap_route_rules_planners.py) cover
both matcher formats. The [native relay test](../../../../backend-go/cmd/listend/native_test.go)
compares Opus PCM and Silero windows on the LEP1 wire with Python fixtures.
