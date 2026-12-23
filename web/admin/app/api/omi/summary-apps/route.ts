import { NextRequest, NextResponse } from "next/server";
import admin, { getDb } from "@/lib/firebase/admin";
import { requireScope } from "@/lib/auth";

export const dynamic = "force-dynamic";

async function fetchSummaryAppIds(): Promise<string[]> {
  const baseUrl = process.env.NEXT_PUBLIC_OMI_API_URL;
  const secret = process.env.OMI_API_SECRET_KEY;
  if (!baseUrl || !secret) {
    throw new Error("OMI API env vars missing");
  }
  const res = await fetch(`${baseUrl}/v1/summary-app-ids`, {
    headers: {
      "secret-key": secret,
    },
    cache: "no-store",
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`Failed to fetch summary app ids: ${res.status} ${text}`);
  }
  const data = await res.json();
  console.log("[summary-apps] data:", data);
  const ids: string[] = Array.isArray(data?.app_ids) ? data.app_ids : [];
  return ids;
}

async function fetchAppsByIds(ids: string[]) {
  const firestore = getDb();
  const collection = firestore.collection("plugins_data");
  const chunkSize = 10;
  const chunks: string[][] = [];
  for (let i = 0; i < ids.length; i += chunkSize) {
    chunks.push(ids.slice(i, i + chunkSize));
  }
  const allDocs: FirebaseFirestore.DocumentData[] = [];
  for (const chunk of chunks) {
    const snap = await collection
      .where(admin.firestore.FieldPath.documentId(), "in", chunk)
      .get();
    snap.forEach((doc) => {
      allDocs.push({ id: doc.id, ...doc.data() });
    });
  }
  return allDocs;
}

export async function GET(request: NextRequest) {
  const authResult = await requireScope(request, "apps:read");
  if (authResult instanceof NextResponse) return authResult;

  try {
    const ids = await fetchSummaryAppIds();
    if (ids.length === 0) {
      return authResult.json([]);
    }
    const apps = await fetchAppsByIds(ids);
    return authResult.json(apps);
  } catch (err: any) {
    console.error("[summary-apps] Error:", err);
    return authResult.json(
      { error: err?.message || "Internal Server Error" },
      { status: 500 }
    );
  }
}

export async function PATCH(request: NextRequest) {
  const authResult = await requireScope(request, "apps:write");
  if (authResult instanceof NextResponse) return authResult;

  try {
    const body = await request.json();
    const { appId, name, description, memory_prompt } = body;

    if (!appId) {
      return authResult.json({ error: "App ID is required" }, { status: 400 });
    }

    const firestore = getDb();
    const appRef = firestore.collection("plugins_data").doc(appId);

    // The backend manages persona descriptions. Omit even unchanged values here because
    // the owner's source choice can change between the read and the write.
    let isPersona = false;
    if (description !== undefined) {
      const app = (await appRef.get()).data();
      isPersona = !!(
        app?.capabilities?.includes("persona") ||
        app?.persona_prompt ||
        app?.private_sources
      );
      if (isPersona && description !== app?.description) {
        return authResult.json(
          { error: "A persona's description can't be edited here" },
          { status: 409 }
        );
      }
    }

    const updateData: any = {};
    if (name !== undefined) updateData.name = name;
    if (description !== undefined && !isPersona)
      updateData.description = description;
    if (memory_prompt !== undefined) updateData.memory_prompt = memory_prompt;

    await appRef.update(updateData);

    return authResult.json({ success: true });
  } catch (err: any) {
    console.error("[summary-apps PATCH] Error:", err);
    return authResult.json(
      { error: err?.message || "Internal Server Error" },
      { status: 500 }
    );
  }
}

export async function POST(request: NextRequest) {
  const authResult = await requireScope(request, "apps:write");
  if (authResult instanceof NextResponse) return authResult;

  try {
    const body = await request.json();
    const appId = body?.appId;

    if (
      typeof appId !== "string" ||
      appId.length === 0 ||
      appId === "." ||
      appId === ".."
    ) {
      return authResult.json({ error: "App ID is required" }, { status: 400 });
    }

    const baseUrl = process.env.NEXT_PUBLIC_OMI_API_URL;
    const secret = process.env.OMI_API_SECRET_KEY;
    if (!baseUrl || !secret) {
      throw new Error("OMI API env vars missing");
    }

    const url = `${baseUrl}/v1/summary-app-ids/${encodeURIComponent(appId)}`;
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "secret-key": secret,
      },
    });

    if (!res.ok) {
      const text = await res.text();
      throw new Error(`Failed to add summary app: ${res.status} ${text}`);
    }

    return authResult.json({ success: true });
  } catch (err: any) {
    console.error("[summary-apps POST] Error:", err);
    return authResult.json(
      { error: err?.message || "Internal Server Error" },
      { status: 500 }
    );
  }
}

export async function DELETE(request: NextRequest) {
  const authResult = await requireScope(request, "apps:write");
  if (authResult instanceof NextResponse) return authResult;

  try {
    const body = await request.json();
    const appId = body?.appId;

    if (
      typeof appId !== "string" ||
      appId.length === 0 ||
      appId === "." ||
      appId === ".."
    ) {
      return authResult.json({ error: "App ID is required" }, { status: 400 });
    }

    const baseUrl = process.env.NEXT_PUBLIC_OMI_API_URL;
    const secret = process.env.OMI_API_SECRET_KEY;
    if (!baseUrl || !secret) {
      throw new Error("OMI API env vars missing");
    }

    const url = `${baseUrl}/v1/summary-app-ids/${encodeURIComponent(appId)}`;
    const res = await fetch(url, {
      method: "DELETE",
      headers: {
        "secret-key": secret,
      },
    });

    if (!res.ok) {
      const text = await res.text();
      throw new Error(`Failed to remove summary app: ${res.status} ${text}`);
    }

    return authResult.json({ success: true });
  } catch (err: any) {
    console.error("[summary-apps DELETE] Error:", err);
    return authResult.json(
      { error: err?.message || "Internal Server Error" },
      { status: 500 }
    );
  }
}
