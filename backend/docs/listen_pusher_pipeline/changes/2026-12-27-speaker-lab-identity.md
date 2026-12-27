# Speaker Lab counts exact identities across all attempts

The [speaker bench](../../../testing/pipeline_lab/speakers/README.md#identity-gates) now reports separate
owner and taught-person precision and recall. An incomplete arm fails its gates. Missing a difficult
conversation used to remove it from every arm's pooled score. The scorer and bench unit tests exercise
wrong-person claims, stranger and unknown truth, and incomplete runs. No serving code or flag changes.
