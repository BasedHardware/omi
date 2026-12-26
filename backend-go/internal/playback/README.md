# Playback timeline

The owner and all recordings come from a single fenced tenant snapshot.
`TestPrivacy` checks owner locks, tombstones and claim membership.
`TestWindows` covers empty piece lists, copied files, late samples and interval subtraction.
`TestClockAndOverlap` exercises gap filling, overlap trimming and the normalized wall clock.

## Randomized claim checks

`FuzzPlaybackClaims` compares rendered PCM against the surviving blocks of
three overlapping claims. The saver and staging SQL are exercised together
in `cmd/workerd` by `FuzzAudioClaims`. It races claimants and cleanup workers,
tracks which uploads and transcriptions still need each file, and checks the
saved bytes and retry clock through crashes, expired claims and late publication.
The files are local to each test and the job and session rows use Postgres.

From backend-go, run the seed cases or let Go mutate and minimize them.

```sh
./scripts/with-postgres.sh go test -v -run '^Fuzz(Audio|Playback)Claims$' ./cmd/workerd ./internal/playback
./scripts/with-postgres.sh go test -parallel=2 -fuzztime=10m -fuzzminimizetime=20x -fuzz '^FuzzAudioClaims$' -run '^$' ./cmd/workerd
go test -fuzztime=5m -fuzz '^FuzzPlaybackClaims$' -run '^$' ./internal/playback
```
