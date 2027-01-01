"""Bounded read-ahead for one authorized sweeper proof. Only encoded bytes leave the main thread."""

from concurrent.futures import wait

from config.refactor_modes import default_on
from utils.batch_pipeline.record_seal_budget import BudgetExhausted
from utils.batch_pipeline.source_audio import download_version, listed_reference, validate_reference
from utils.executors import storage_executor, submit_with_context
from utils.other.private_sync_get_metrics import Reader, object_get_reader

# Keep at most four small payloads (48 MiB listed size) in flight in the 1 GiB CronJob.
WINDOW = 4
MAX_BYTES = 12 * 1024 * 1024
GET_TIMEOUT = 60.0  # Match the serial read_reference payload GET.


class SweepDownloads:
    def __init__(self, client, uid, cid, chunks, budget):
        self.client, self.uid, self.cid = client, uid, cid
        self.chunks, self.budget = chunks, budget
        self.pending = {}

    @object_get_reader(Reader.BATCH_SOURCE)
    def _get(self, chunk, default_bucket, allowed):
        ref = listed_reference(chunk, default_bucket)
        validate_reference(ref, self.uid, self.cid, allowed)
        blob = self.client.bucket(ref['bucket']).blob(ref['path'], generation=ref['generation'])
        return download_version(blob, ref['generation'], chunk['metageneration'], self.budget.timeout(GET_TIMEOUT))

    def take(self, index, default_bucket, allowed):
        self.budget.check()
        # The final object is already decoded by precheck_record_tail. Leave unversioned,
        # oversized and memoized fragment reads on the original serial path.
        for i in range(index, min(index + WINDOW, len(self.chunks) - 1)):
            if i in self.pending:
                continue
            chunk = self.chunks[i]
            if (
                not chunk.get('source_metadata_reuse')
                or 'metadata' not in chunk
                or type(chunk.get('metageneration')) is not int
                or chunk['metageneration'] <= 0
                or type(chunk.get('size')) is not int
                or not 0 < chunk['size'] <= MAX_BYTES
                or (chunk.get('storage_class') == 'COLDLINE' and chunk.get('raw_offset_samples') is not None)
                or not default_on('BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED')
            ):
                break
            self.pending[i] = submit_with_context(storage_executor, self._get, chunk, default_bucket, allowed)
        return self.pending.pop(index, None)

    def close(self):
        # On early refusal, drain started reads before advancing to another owner.
        # The sweep alarm still interrupts the main thread, including this wait.
        running = [future for future in self.pending.values() if not future.cancel()]
        self.pending.clear()
        if running:
            _, unfinished = wait(running, timeout=self.budget.timeout(GET_TIMEOUT))
            if unfinished:
                raise BudgetExhausted()
