# Account wipe covers Go-written stores

Status: open.

Keep affected Go writers off the traffic map. Each top-level tenant store
needs an owner-scoped wipe or a consumer that rechecks the deletion marker
after writing and removes its output if blocked. Search intents need the
rootless retry purge and the Typesense consumer's check after writing.
Apply the tracked SCA-8351 prerequisite to Dream Stage stores.
