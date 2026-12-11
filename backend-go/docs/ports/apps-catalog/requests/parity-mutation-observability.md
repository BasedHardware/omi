# Catalog mutation observability

The full Round 9 corpus matched all 79 Python outcomes and detected 341 comparator
perturbations. The default live mutation run killed 10 of 20. The catalog lane
adds a detail case that verifies both Redis counter writes and exercises a
fractional price.

The remaining seed includes duplicate Redis cache writes and a duplicated access
check whose creator-marker result is already cached. The current harness compares
final Redis values and Firestore cost. Identical Redis writes leave the same value
and TTL settings, so a final-state comparison cannot distinguish their count.
A scoped Redis command counter could check request work against the unmutated
draft benchmark, including the read count on the duplicate access check if that
scenario actually performs a second Redis call.

Other surviving changes affect only representation or internal scores. The
comparator compares JSON numbers by value. Exponent spelling changes leave the
catalog response equal. Snapshot timestamp text without fractional seconds and
text with six zero fractional digits parse to the same instant. The rank factor
change scales the scores uniformly and the ranked v2 response exposes their
order. Assess which of these are equivalent for this contract before treating
them as evidence of lost corpus coverage. A Redis cache wire contract or raw
response checks would need explicit scope and real client or interoperability
requirements.
