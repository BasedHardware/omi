# Retired client routes

| Rule | Test |
| --- | --- |
| Validate the date window, last scalar value, cursor and limit before returning the disabled list | TestListParameters |
| Require one speaker identity source and a tapped line within the selection | TestSpeakerSelection |
| Preserve marker, counter, status, body and redirect headers across the ten routes | TestCompat in cmd/apidreplay |
