# Firestore recording facts

The worker checks the document version and deletion marker under a tenant
fence. SQL commits the receipt and projection together before the Firestore
delete. A lost commit reply and a second replica can both retry that receipt.
Expired documents are discarded even if TTL cleanup lags the SQL GC.
`TestTwoDrainsDeleteOnlyCommittedFacts` drives two independent passes.
