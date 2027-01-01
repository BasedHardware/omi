# Private-sync GET attribution

The Nov 15 Pusher image replaced `634484b20ec6` with `0714c5198be8`. Gapped,
unframed originals began contributing playback entries once the writer's
manifest proved their frame positions. Each of those manifests needed two
storage requests each time inventory discovery or per-pack decoding resolved
the manifest, one for metadata and one for the body.
Durable receipt readback and the 300-second refresh interval stayed the same.

## Readback

Compare the fresh service-level counter against the native private-sync
bucket's `ReadObject` and `GetObjectMetadata` series over the same full hour.
Catalog any uncovered workloads before treating the counter as a full bucket
census. GCS also serves clients using signed playback URLs directly.

```promql
sum by (job, service_name, reader, kind) (increase(omi_private_sync_object_get_total[1h]))
```

```promql
sum by (method) (
  increase(storage_googleapis_com:api_request_count{
    bucket_name="omi-private-cloud-sync",method=~"ReadObject|GetObjectMetadata"
  }[1h])
)
```

The expected reduction is one redundant metadata request for each eligible
manifest whose re-read uses the current generation and metageneration from
its listing. The payload remains a live, conditional GET. Set
`PRIVATE_SYNC_LISTED_MANIFEST_READ_ENABLED=false` to restore the metadata
reload. A stale listing takes the same fallback path. A missing object
remains missing.

Compare one scrape job per workload. Identify workloads without `service_name`
by `job`. The cap is eight reader values
times two kinds per process. The counter measures authenticated SDK attempts
and includes SDK retries and ranges. Direct client requests using signed URLs
and requests outside the shared client remain in the native bucket total.
The `other` reader is part of the instrumented subtotal and includes such
calls as the Pusher write path's chunk existence and collision checks.

## Caller attribution (SCA-6215)

`omi_private_sync_call_total{reader, caller, kind, storage_class}` counts the
same GETs plus private-sync LISTs (`kind="list"`), labelled with the first
first-party frame outside the storage plumbing (`module:function`). One reader can be reached
from many call paths; for example, `playback_inventory` (`list_packs`) is
reached from playback, merges, the record lane and the repair jobs. Price a
read or LIST cut on the caller that makes the calls, not on the reader.
Each process keeps at most 64 caller values; extra ones report `overflow`.
Calls made from worker threads with no first-party frame report `unknown`.

`storage_class` is the object's class as GCS returned it: the payload GET's
`x-goog-storage-class` header, or the metadata GET's `storageClass` field
(`standard`, `nearline`, `coldline`, `archive`, else `other`). LISTs, failed
reads and streamed metadata reads report `none`; a LIST op is billed by the
bucket, not by the classes of the items it returns. Only Coldline objects bill
retrieval and Coldline Class B, so the Coldline reader is:

```promql
sum by (service_name, reader, caller, kind) (rate(omi_private_sync_call_total{storage_class="coldline"}[1h]))
```

Coverage (should be at least 90% of the native ReadObject + GetObjectMetadata +
ListObjects rate from instrumented services):

```promql
sum(rate(omi_private_sync_call_total[1h]))
```

Top callers:

```promql
topk(15, sum by (caller, kind) (rate(omi_private_sync_call_total[1h])))
```

## Regional audio metadata

The shared Python storage transport counts individual metadata GET attempts on the configured
canonical regional bucket, including retries and failed requests. It excludes LIST pages and
payload downloads. Group attempts by the nearest recognized workload on the worker stack.

    sum by (purpose) (increase(omi_regional_audio_metadata_total[1h]))

The fixed purposes are `playback`, `admission`, `retry`, `repair`, `close`, `late_upload`, `ack`,
`merge` and `other`. Unrecognized callers, including the device shadow, count as `other`.
Compare the same serving revisions before and after changing reader settings. These counts
exclude Go traffic and do not identify recordings or distinguish repeated reads of one object.
