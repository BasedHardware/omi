# Count missing playback saves and mark them owed

Release can run a single Job from a reviewed workerd digest without changing the
Deployment. This reads the session log only. It cannot prove bucket existence or
playability. Never shorten the staging window on this evidence alone. See the
[retention checks](README.md) and [saver gates](../../../backend/docs/runbooks/batch-runtime-ramp.md#standalone-saver-deployment).

## Before starting

Use one Job at a time. Confirm migrations 026 and 030 and the privacy tables are present.
Record the read budget and check database headroom. This walks one partial
index, oldest first. PostgreSQL may choose `session_audio_age_cover` or the older
`session_audio_age` until a later migration drops the old one, and the plan check
accepts and prints either. The old index also holds pieces that the query then
filters out, so its walk can read more. Both give the same pieces: complete ones with
a result, a staged object reference and a potentially outstanding playback state.
Saved and erased copies, copies scheduled for a purge, refused phone retries, other states outside that index and older copies
outside the staging window are **not measured**. Do not report them as zero.
Before 2026-12-23T04:29:00Z settlement removed the temporary copy but left its
URI. Indexed pieces settled before that instant count as `copy_not_kept`.
They cannot be marked. Settlement at the boundary still qualifies.

Read the generic EXPLAIN checks first. Each half-open range is one minute by
default (`--window 1m`). A 50,001st raw entry triggers a retry in halves.
More than 50,000 copies at one microsecond stops the run. Each cursor fetch
takes at most 4,096 pieces plus indexed session and privacy lookups. No statement
may reach 100,000 rows. The Job exits on a refused plan, a 2 s lock wait or a
5 s statement timeout. Stop for load. Use `--pause 200ms` to throttle between
read windows and between write batches (default zero).

A dry run sets the connection read-only. Inside an approved pod with a SELECT-only
login and the reviewed static Linux amd64 binary, run `./workerd owe-audio`.
Supply the existing mode and `DATABASE_URL` via the environment. Never print
the URL or pass it on the command line. Apply and undo need the runtime writer.

Set IMAGE to the full built image reference pinned by digest. Check every serving
workerd pod and keep the mode unchanged through the run. The Job checks its own
environment only. Unset, empty and on are unsafe. For the first step keep dispatch
off and the saver stopped. In pull a running saver can immediately take new work.

```bash
owe_job() {
  local ns=prod-omi-backend mode job
  [[ $IMAGE == *@sha256:* ]] || return 1
  mode=$(kubectl -n "$ns" get pods -l app.kubernetes.io/instance=prod-omi-workerd -o json |
    jq -er '[.items[].spec.containers[] | select(.name=="workerd") |
      ([.env[] | select(.name=="GO_BATCH_SAVE_SESSION_AUDIO").value][0] // "on")] |
      unique | select(length==1 and (.[0]=="off" or .[0]=="pull")) | .[0]') || return 1
  job=$(jq -n --arg image "$IMAGE" --arg mode "$mode" --args '
    {apiVersion:"batch/v1",kind:"Job",metadata:{generateName:"owe-audio-"},
     spec:{backoffLimit:0,template:{spec:{
       restartPolicy:"Never",automountServiceAccountToken:false,
       securityContext:{runAsNonRoot:true,seccompProfile:{type:"RuntimeDefault"}},
       containers:[{name:"inventory",image:$image,args:(["owe-audio"]+$ARGS.positional),
         securityContext:{allowPrivilegeEscalation:false,readOnlyRootFilesystem:true,capabilities:{drop:["ALL"]}},
         resources:{requests:{cpu:"100m",memory:"128Mi"},limits:{memory:"1Gi"}},
         env:[{name:"GO_BATCH_SAVE_SESSION_AUDIO",value:$mode},
              {name:"DATABASE_URL",valueFrom:{secretKeyRef:{name:"prod-omi-workerd-runtime",key:"DATABASE_URL"}}}]
       }]}}}}' -- "$@" | kubectl -n "$ns" create -f - -o name) || return 1
  echo "$job"
  kubectl -n "$ns" logs -f "$job" --pod-running-timeout=5m &&
    kubectl -n "$ns" wait --for=condition=complete "$job" --timeout=60s
}
```

1. Run `owe_job`. Retain the aggregate output privately. Progress every minute
   gives elapsed seconds, the window time (`next`), `pieces_read` including split
   retries and cumulative `rows_read` from Postgres transaction counters (heap
   tuples, excluding index-only visits, catalogs and aborted batches). The final
   report supersedes earlier checkpoints. After interruption use
   `owe_job --from "$NEXT"` with the last printed UTC time. The start is clamped
   to the current staging limit. Sessions and people can recur across parts.
   Use one uninterrupted dry run for distinct counts. Successive windows see
   successive snapshots, so rerun for changes behind the cursor.
2. Review the gap in `total`, `publish_day` and `expiry_day`. Publish day is UTC
   last result time (otherwise last chunk), today and 13 previous days including
   zeros. Expect zero since tracking began. Each bucket counts distinct people
   and sessions. Add `marked_pieces_by_expiry_day` to the corresponding missing
   piece count for the full eligible population. Skips count pieces by reason,
   including those already marked. Only published, unsettled pieces with live
   copies and no refusal, deletion or purge qualify. Age starts at object
   generation time (received time for legacy generations). The staging limit
   changes from 14 to 7 days at 2027-01-11T18:00Z. Copies reaching seven days
   before then and still retained at the change expire together at that instant.
3. Run `owe_job --apply --max 200` once. Keep the first line's exact `run_stamp`
   even if interrupted. Each window is marked before reading the next, in
   expiry order. The Job takes the publication lock and rechecks the selected
   piece. A changed piece waits for a fresh run. The maximum batch is 200.
   `--max` limits committed marks. If it stops mid-window, `next` replays that
   window safely, including timestamp ties. Apply counts describe observations
   during the walk. Earlier batches can already have marked later pieces.
   Use `--expires-before 2027-01-01T00:00:00Z` on both passes for an exclusive
   cutoff. SIGTERM stops further batches. Check `changed` and repeat the dry run.
4. Compare the decrease with marks and saver activity. Check privacy, quality,
   load and cost before any further step. Only then run
   `owe_job --apply --from "$NEXT"` using the apply position, retain its new
   stamp and repeat the full dry read. No service install, schedule or feature
   switch is part of this operation. Remove each completed Job by name after
   retaining the output.

## Effects and undo

`cmd/workerd/main.go` returns before worker setup. In `session_audio.go`,
`openAudioTasks` leaves automatic dispatch disabled for off and pull, and
`saveAudio` returns after counting. The store's `offersAudio` also refuses automatic
offers in these modes. No Cloud Task is sent by adding a mark. A separate pull
saver can claim it and explicitly call `HandBackAudio`, which can send a task.

The unsaved gauge rises by new outstanding sessions. Oldest owed uses publication
time, including leases. An old mark can immediately put `omi-go-session-audio-overdue`
above one day (fires after 15 minutes). Unsaved-share and conflict measure actual
save outcomes, and purge-overdue measures purge passes. Marking changes none of
those counters directly. The sample can show fewer missing marks. Marking does
not remove an expiring file. A pull backlog can activate the slow-saver alert
when the full saver fleet is requested.

Stop the Job before undo. Run `owe_job --undo "$STAMP"` using exactly the UTC
microsecond stamp printed before writes, one stamp per run. Never supply an
approximate time or a time range. Only live sessions still bearing that exact
value are cleared. A claim changes the timestamp, and completed saves and later
leases remain intact. This assumes no independent writer used the identical
microsecond. Repeat the dry read and compare with the undo count.
