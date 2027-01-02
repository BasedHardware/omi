import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
export const dynamic = "force-dynamic";

const OMI_API_BASE_URL = process.env.NEXT_PUBLIC_OMI_API_URL;
const OMI_API_SECRET_KEY_BASE = process.env.OMI_API_SECRET_KEY;

export async function POST(
  req: NextRequest,
  props: { params: Promise<{ app_id: string }> }
) {
  const params = await props.params;
  const authResult = await requireScope(req, "apps:write");
  if (authResult instanceof NextResponse) return authResult;

  if (!OMI_API_BASE_URL) {
    return authResult.json(
      { error: "OMI API base URL not configured" },
      { status: 500 }
    );
  }
  if (!OMI_API_SECRET_KEY_BASE) {
    return authResult.json(
      { error: "OMI API secret key not configured" },
      { status: 500 }
    );
  }

  try {
    const incomingForm = await req.formData();

    // Validate required fields
    const appId =
      ((incomingForm.get("app_id") as string) || params.app_id) ?? "";
    const uid = incomingForm.get("uid");
    if (!appId) {
      return authResult.json({ error: "app_id is required" }, { status: 400 });
    }
    if (typeof uid !== "string" || !uid.trim()) {
      return authResult.json({ error: "uid is required" }, { status: 400 });
    }

    // Ensure app_id in body matches path param if present
    if (params.app_id && appId !== params.app_id) {
      return authResult.json({ error: "app_id mismatch" }, { status: 400 });
    }

    const data: Record<string, string> = {};
    for (const field of [
      "name",
      "description",
      "memory_prompt",
      "chat_prompt",
      "persona_prompt",
      "image_url",
    ]) {
      const value = incomingForm.get(field);
      if (typeof value === "string") {
        data[field === "image_url" ? "image" : field] = value;
      }
    }

    const outbound = new FormData();
    outbound.append("owner_uid", uid);
    outbound.append("app_data", JSON.stringify(data));
    const image = incomingForm.get("image");
    if (image && typeof image !== "string") {
      outbound.append("file", image, image.name || "upload");
    }

    const url = `${OMI_API_BASE_URL}/v1/admin/apps/${encodeURIComponent(
      appId
    )}`;
    const res = await fetch(url, {
      method: "PATCH",
      redirect: "error",
      headers: {
        "secret-key": OMI_API_SECRET_KEY_BASE,
        "X-Admin-User": authResult.uid,
      },
      body: outbound,
    });

    const text = await res.text();
    let json: any = null;
    try {
      json = text ? JSON.parse(text) : {};
    } catch {
      json = { message: text };
    }

    if (!res.ok) {
      return authResult.json(
        { error: json?.detail || json?.error || "Update failed" },
        { status: res.status }
      );
    }

    return authResult.json(json || { ok: true });
  } catch (err: any) {
    return authResult.json(
      { error: err?.message || "Unexpected error" },
      { status: 500 }
    );
  }
}
