# Compare Python and pushd custody windows

[Shadow custody comparison](../audio-custody-and-playback.md#shadow-custody-comparison)
adds a default-off tee and a count-only join for SCA-8610 / SCA-8182. The
synthetic cases in `tests/unit/test_custody_mirror.py` and
`backend-go/cmd/pushd/mirror_test.go` cover pre-ID audio, 103, 104, silence,
minute cuts, overlap, gaps and reconnect. Roll back by setting the percentage
to zero and draining shadow sockets. No serving route changes.
