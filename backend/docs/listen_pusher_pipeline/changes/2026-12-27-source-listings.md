# Source listings during conversation deletion

Ask the same question about listings for every source. The claim checks for a living conversation in its
transaction. Later audio passes check again and keep the job due while another conversation lists the source.
Open merges defer the decision until cleanup settles. This uses the existing marks and jobs without a flag.
Update delete handlers and audio workers together. Earlier workers use their earlier listing rules.

See [the delete route and audio pass tests](../../../tests/integration/test_source_listings_emulator.py).
