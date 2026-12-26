import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";

export const dynamic = "force-dynamic";

const OMI_API_URL = process.env.NEXT_PUBLIC_OMI_API_URL;
const OMI_SECRET_KEY = process.env.OMI_API_SECRET_KEY;

// GET /api/omi/announcements - List all announcements
export async function GET(request: NextRequest) {
  const authResult = await requireScope(request, "content:read");
  if (authResult instanceof NextResponse) return authResult;

  try {
    const url = new URL(request.url);
    const type = url.searchParams.get("type");
    const activeOnly = url.searchParams.get("active_only") === "true";

    const upstream = new URLSearchParams();
    if (type) upstream.set("announcement_type", type);
    if (activeOnly) upstream.set("active_only", "true");
    const query = upstream.toString();
    const apiUrl = `${OMI_API_URL}/v1/announcements/all${
      query ? `?${query}` : ""
    }`;

    const res = await fetch(apiUrl, {
      headers: {
        "secret-key": OMI_SECRET_KEY!,
      },
      cache: "no-store",
    });

    if (!res.ok) {
      const text = await res.text();
      throw new Error(`Backend error: ${res.status} ${text}`);
    }

    const data = await res.json();
    return authResult.json(data);
  } catch (err: any) {
    console.error("[announcements GET] Error:", err);
    return authResult.json(
      { error: err?.message || "Internal Server Error" },
      { status: 500 }
    );
  }
}

// POST /api/omi/announcements - Create announcement
export async function POST(request: NextRequest) {
  const authResult = await requireScope(request, "content:write");
  if (authResult instanceof NextResponse) return authResult;

  try {
    const body = await request.json();

    const res = await fetch(`${OMI_API_URL}/v1/announcements`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "secret-key": OMI_SECRET_KEY!,
      },
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      const text = await res.text();
      throw new Error(`Backend error: ${res.status} ${text}`);
    }

    const data = await res.json();
    return authResult.json(data);
  } catch (err: any) {
    console.error("[announcements POST] Error:", err);
    return authResult.json(
      { error: err?.message || "Internal Server Error" },
      { status: 500 }
    );
  }
}
