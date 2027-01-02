import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import {
  ControlTowerUnavailableError,
  listOpsJobs,
  setOpsJobEnabled,
} from "@/lib/ops-jobs";

export const dynamic = "force-dynamic";

function unavailable(
  auth: Exclude<Awaited<ReturnType<typeof requireScope>>, NextResponse>,
  error: unknown
) {
  const status =
    error instanceof ControlTowerUnavailableError ? error.status : undefined;
  console.error("control tower:", status ?? error);
  if (status === 404) return auth.json({ error: "No such job" }, { status: 404 });
  return auth.json({ error: "Control Tower is unavailable" }, { status: 502 });
}

export async function GET(request: NextRequest) {
  const auth = await requireScope(request, "ops:read");
  if (auth instanceof NextResponse) return auth;
  try {
    return auth.json(await listOpsJobs());
  } catch (error) {
    return unavailable(auth, error);
  }
}

/** Switch one job on or off. Body: { id, enabled, note? }. */
export async function PATCH(request: NextRequest) {
  const auth = await requireScope(request, "ops:write");
  if (auth instanceof NextResponse) return auth;

  let body: { id?: unknown; enabled?: unknown; note?: unknown };
  try {
    body = await request.json();
  } catch {
    return auth.json({ error: "Invalid JSON body" }, { status: 400 });
  }
  if (typeof body?.id !== "string" || !/^[\w.-]{1,40}:[^\x00-\x1f]{1,200}$/.test(body.id))
    return auth.json({ error: "id must be a job id" }, { status: 400 });
  if (typeof body.enabled !== "boolean")
    return auth.json({ error: "enabled must be true or false" }, { status: 400 });
  if (body.note !== undefined && typeof body.note !== "string")
    return auth.json({ error: "note must be a string" }, { status: 400 });

  try {
    const result = await setOpsJobEnabled(
      body.id,
      body.enabled,
      auth.email ?? auth.uid,
      body.note?.slice(0, 500)
    );
    return auth.json(result);
  } catch (error) {
    return unavailable(auth, error);
  }
}
