import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import { getDb } from "@/lib/firebase/admin";
import { withoutDeletedEvidence } from "@/lib/deleted-content";

export const dynamic = "force-dynamic";

export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ caseRef: string }> }
) {
  const authResult = await requireScope(request, "users:read");
  if (authResult instanceof NextResponse) return authResult;

  const { caseRef } = await params;

  try {
    const db = getDb();
    const query = db
      .collectionGroup("fair_use_events")
      .where("case_ref", "==", caseRef)
      .limit(1);
    const snapshot = await query.get();

    if (snapshot.empty) {
      return authResult.json(
        { error: `Case ${caseRef} not found` },
        { status: 404 }
      );
    }

    const doc = snapshot.docs[0];
    const pathParts = doc.ref.path.split("/");
    const uid = pathParts.length >= 2 ? pathParts[1] : "";
    const [data] = await withoutDeletedEvidence(
      db.collection("users").doc(uid),
      [doc.data()]
    );

    return authResult.json({
      ...data,
      uid,
      event_id: doc.id,
      created_at: data.created_at?.toDate?.()?.toISOString() || data.created_at,
      resolved_at:
        data.resolved_at?.toDate?.()?.toISOString() || data.resolved_at,
    });
  } catch (error) {
    console.error("Error looking up case:", error);
    return authResult.json(
      { error: "Failed to look up case" },
      { status: 500 }
    );
  }
}
