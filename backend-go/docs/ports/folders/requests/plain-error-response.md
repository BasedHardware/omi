`folders-get-malformed` records a plain-text 500. `apix.Error` always encodes its detail as JSON.

Decide whether to accept the common JSON envelope or add a plain-text error form to `apix.Error` that retains its status and closed reason.
