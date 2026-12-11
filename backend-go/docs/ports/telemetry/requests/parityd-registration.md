Add `"telemetry": mountTelemetry,` to `registered` in `backend-go/cmd/parityd/main.go`.
This lets the shared parity runner replay the telemetry corpus through the lane's named factory.
