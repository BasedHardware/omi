# Deleting oversized conversation documents

When Firestore rejects the source update during speaker retraction because of the document size limit,
retraction retries in a fresh transaction. The transaction verifies the existing deletion tombstone, which
already fences speaker publication, and commits the profile and enrollment changes without rewriting the
conversation document. The delete then continues through the existing cleanup and hard-delete path.

The HTTP regression test injects the Firestore size error at the source write and checks for
`204 tombstoned` followed by `204 already_deleted` on retry (SCA-7631).
