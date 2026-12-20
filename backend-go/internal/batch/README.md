# Batch compute wire

This package defines the remote GPU worker's request, lease, result and
settlement types. `cmd/workerd` accepts those messages and the session store
owns reservation and settlement state. The pure `rules` subpackage contains
compute validation and the P-ASSIGN transcript construction and remap rules.
