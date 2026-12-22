# LEP1 quiet rollover accounting and rollback (SCA-8046)

With shadow VAD on, successful server-batch quiet rollovers now contribute
to the existing direct and LEP1 rotation counters. The duration-cap metric
still excludes them. A failed seal contributes nothing until admitted.
This corrects the numerator for the [rotation comparison](../../../../backend-go/deploy/listend/README.md#live-lep1-sample-and-kill-switch-sca-9616)
without changing the audio, quiet decision, successor or session clock.
Use a fresh direct window after all receivers serve this change. The
[receiver test](../../../tests/unit/test_listen_receiver_opus_frame_capacity.py)
exercises direct cohort admission and retry. Edge remains at zero until
Release arms the [guard](../../../../.github/scripts/listend_edge_guard.py).

The receiver also counts LEP1 session outcomes separately so a fleet
average cannot hide a failing sample. Live sessions use the existing
transcript classifier. Batch sessions record terminal internal closes
separately and never enter the live transcript denominator.

Windowed first-text latency follows the LEP1 flag captured when the STT
socket opens. Settled reconnects follow the original socket even across
a change of route. Both still contribute to the fleet totals. Roll out
all accounting replicas before starting the sample.
