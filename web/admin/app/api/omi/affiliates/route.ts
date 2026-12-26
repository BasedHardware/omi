import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import {
  goaffproGet,
  pendingRows,
  GoAffProRateLimit,
  GoAffProError,
  GOAFFPRO_ROSTER_PERMISSION_MESSAGE,
  errorSummary,
  rateLimitResponse,
} from "@/lib/goaffpro";
export const dynamic = "force-dynamic";

const LIST_FIELDS = [
  "id",
  "name",
  "first_name",
  "last_name",
  "email",
  "ref_code",
  "coupon",
  "status",
  "phone",
  "country",
  "city",
  "website",
  "payment_method",
  "created_at",
  "updated_at",
  "group_id",
].join(",");

// GoAffPro returns empty objects when filtering by id without an explicit
// fields list. Pass the full set of fields we want to render in the detail
// dialog.
const DETAIL_FIELDS = [
  ...LIST_FIELDS.split(","),
  "facebook",
  "twitter",
  "instagram",
  "address_1",
  "state",
  "zip_code",
  "payment_details",
  "comments",
  "personal_message",
  "registration_ip",
].join(",");

export async function GET(request: NextRequest) {
  const authResult = await requireScope(request, "finance:read");
  if (authResult instanceof NextResponse) return authResult;

  let action = "list";
  try {
    const { searchParams } = new URL(request.url);
    action = searchParams.get("action") || "list";

    if (action === "list") {
      const limit = Math.min(
        parseInt(searchParams.get("limit") || "50", 10) || 50,
        250
      );
      const offset = parseInt(searchParams.get("offset") || "0", 10) || 0;
      const status = searchParams.get("status") || "";
      const search = searchParams.get("search")?.trim() || "";

      // Search uses a different endpoint that supports keyword matching across
      // columns. Its response wraps the list under `result.affiliates`, not at
      // the top level like the regular list endpoint.
      if (search) {
        const params = new URLSearchParams({
          keyword: search,
          in: "name,email,ref_code,coupon",
          fields: LIST_FIELDS,
          limit: String(limit),
          operator: "contains",
        });
        const res = await goaffproGet(
          `/admin/affiliates/search?${params.toString()}`
        );
        if (!Array.isArray(res.result?.affiliates))
          throw new Error("Missing search results");
        return authResult.json({
          affiliates: res.result.affiliates,
          has_more: false, // search endpoint doesn't paginate
          offset: 0,
          limit,
        });
      }

      const params = new URLSearchParams({
        fields: LIST_FIELDS,
        limit: String(limit),
        offset: String(offset),
      });
      if (status) params.set("status", status);

      const res = await goaffproGet(`/admin/affiliates?${params.toString()}`);
      const affiliates = res.affiliates;
      if (!Array.isArray(affiliates)) throw new Error("Missing affiliate list");
      return authResult.json({
        affiliates,
        has_more: affiliates.length === limit,
        offset,
        limit,
      });
    }

    if (action === "detail") {
      const id = searchParams.get("id");
      if (!id || !/^\d+$/.test(id)) {
        return authResult.json({ error: "id is required" }, { status: 400 });
      }

      // GoAffPro doesn't have a singular GET /admin/affiliates/{id}, so use the
      // list endpoint with id filter. The fields parameter is required — without
      // it the API returns an empty object for filtered queries.
      const res = await goaffproGet(
        `/admin/affiliates?id=${id}&limit=1&fields=${DETAIL_FIELDS}`
      );
      if (!Array.isArray(res.affiliates))
        throw new Error("Missing affiliate list");
      const affiliate = res.affiliates.find(
        (entry: { id: number | string }) => String(entry.id) === id
      );
      if (!affiliate) {
        return authResult.json(
          { error: "Affiliate not found" },
          { status: 404 }
        );
      }

      // Pull aggregate stats and pending balance in parallel
      const [statsRes, pendingRes] = await Promise.allSettled([
        goaffproGet(
          `/admin/orders?affiliate_id=${id}&status=approved&fields=id&limit=1`
        ),
        goaffproGet(`/admin/payments/pending?affiliate_id=${id}`),
      ]);

      // Honor the longer pause, even when a different request also failed.
      let delay = 0;
      for (const result of [statsRes, pendingRes]) {
        if (
          result.status === "rejected" &&
          result.reason instanceof GoAffProRateLimit
        ) {
          delay = Math.max(delay, result.reason.seconds);
        }
      }
      if (delay) throw new GoAffProRateLimit(delay);
      if (statsRes.status === "rejected") throw statsRes.reason;
      if (pendingRes.status === "rejected") throw pendingRes.reason;
      const balances = pendingRows(pendingRes.value.pending);
      const pendingEntry = balances.find(
        (row) => String(row.affiliate_id) === id
      );
      if (balances.length && !pendingEntry)
        throw new Error("Mismatched affiliate balance");

      // A one-order preview cannot supply a total. No pending row also
      // doesn't tell us how much the affiliate earned or was paid historically.
      const total_orders =
        statsRes.value.total_results ??
        (statsRes.value.orders?.length === 0 ? 0 : null);

      return authResult.json({
        affiliate,
        stats: {
          total_orders,
          pending_amount: pendingEntry?.pending ?? 0,
          total_earned: pendingEntry?.total_earned ?? null,
          total_paid: pendingEntry?.total_paid ?? null,
        },
      });
    }

    return authResult.json({ error: "Invalid action" }, { status: 400 });
  } catch (error) {
    if (error instanceof GoAffProRateLimit)
      return rateLimitResponse(authResult, error);
    console.error(`[affiliates] GET ${action} failed: ${errorSummary(error)}`);
    const permissionDenied =
      error instanceof GoAffProError && error.permissionDenied;
    return authResult.json(
      {
        error: permissionDenied
          ? GOAFFPRO_ROSTER_PERMISSION_MESSAGE
          : "Unable to load affiliates. Try refreshing.",
        ...(permissionDenied ? { permission_denied: true } : {}),
      },
      { status: 502 }
    );
  }
}
