import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import { ControlTowerUnavailableError, opsJobHistory } from "@/lib/ops-jobs";

export const dynamic = "force-dynamic";

/** Recent runs and on/off events of one job. ?id=<machine:label> */
export async function GET(request: NextRequest) {
  const auth = await requireScope(request, "ops:read");
  if (auth instanceof NextResponse) return auth;
  const id = request.nextUrl.searchParams.get("id") ?? "";
  if (!/^[\w.-]{1,40}:[^\x00-\x1f]{1,200}$/.test(id))
    return auth.json({ error: "id must be a job id" }, { status: 400 });
  try {
    return auth.json(await opsJobHistory(id));
  } catch (error) {
    const status =
      error instanceof ControlTowerUnavailableError ? error.status : undefined;
    console.error("control tower history:", status ?? error);
    if (status === 404) return auth.json({ error: "No such job" }, { status: 404 });
    return auth.json({ error: "Control Tower is unavailable" }, { status: 502 });
  }
}
