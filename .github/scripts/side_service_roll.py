"""Only the fixed messaging Job can be changed, under its existing workflow lock."""

import sys

import messaging_operations as messaging
import notifications_job_image_only as cloud
from side_service_image import bind, command, dispatch
from worker_image_only import digest, require

JOB = "projects/based-hardware/locations/us-central1/jobs/messaging-maintenance-job"


def configuration(job):
    require(not job.keys() - cloud.CONFIG_FIELDS - cloud.OUTPUT_FIELDS - {"etag"}, "Unknown Job fields")
    require(
        job["name"] in (JOB, JOB.replace("based-hardware", "208440318997")) and not job.get("deleteTime"),
        "Wrong or deleted Job",
    )
    return {**{key: job[key] for key in cloud.CONFIG_FIELDS if key in job}, "name": JOB}


def job_roll(roll, apply, request):
    before, after = roll.images
    live = request(JOB)
    generation = roll.generation + int(roll.inverse)
    cloud.require_live_generation(live, str(generation))
    current = configuration(live)

    def patch(document, validate_only=True):
        body = {**document, "etag": live["etag"]}
        result, _ = cloud.patch_job(request, body, job_name=JOB, validate_only=validate_only)
        return configuration(result)

    target = messaging.validate_image_change(current, before, after, patch)
    bind(roll, live["uid"], digest(target if roll.inverse else current), apply)
    if not apply:
        return
    require(patch(target, False) == target, "Unexpected update result")
    updated = request(JOB)
    cloud.require_live_generation(updated, str(generation + 1))
    require(updated["uid"] == live["uid"] and configuration(updated) == target, "Job readback drift")
    print(f"Updated messaging-maintenance-job generation {generation + 1} to {after}. Scheduled execution pending.")


if __name__ == "__main__":
    roll = dispatch()
    apply = {"prepare": False, "apply": True}[sys.argv[1]]
    token = command("gcloud", "auth", "print-access-token", "--quiet")
    job_roll(roll, apply, lambda path, body=None: cloud.request_job(token, path, body))
