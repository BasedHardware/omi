import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import { isUserGrowthPublic } from "@/lib/public-user-growth";
import { getUserGrowthSeries, sliceSeries } from "@/lib/services/user-growth";

export const dynamic = "force-dynamic";

// Aggregate counts only: no UIDs, emails or other user-level data. Needs an
// admin with analytics:read unless ADMIN_PUBLIC_USER_GROWTH=on.
export async function GET(request: NextRequest) {
  let respond: (body: unknown, init?: ResponseInit) => NextResponse =
    NextResponse.json;
  let cacheControl = "public, max-age=300, s-maxage=300";
  if (!isUserGrowthPublic()) {
    const authResult = await requireScope(request, "analytics:read");
    if (authResult instanceof NextResponse) return authResult;
    respond = authResult.json;
    cacheControl = "private, no-store";
  }

  try {
    const { searchParams } = new URL(request.url);
    const series = await getUserGrowthSeries();
    const body = sliceSeries(series, searchParams.get("days"));
    return respond(body, { headers: { "Cache-Control": cacheControl } });
  } catch (error: any) {
    console.error("Public user-growth error:", error);
    return respond({ error: "Failed to fetch user growth" }, { status: 500 });
  }
}
