import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import { getDb } from "@/lib/firebase/admin";
import { isSafeDocumentId } from "@/lib/firestore-doc-id.mjs";
import { auditUserDataRead } from "@/lib/audit-user-read";
import { withoutDeletedEvidence } from "@/lib/deleted-content";

export const dynamic = "force-dynamic";

export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ uid: string }> }
) {
  const authResult = await requireScope(request, "users:read");
  if (authResult instanceof NextResponse) return authResult;

  const uid = (await params).uid;
  if (!isSafeDocumentId(uid)) {
    return authResult.json({ error: "Invalid uid" }, { status: 400 });
  }

  const auditFailure = await auditUserDataRead(request, authResult, {
    route: "GET /api/omi/fair-use/user/[uid]",
    targetUid: uid,
    fieldsAccessed: [
      "fair_use_state",
      "fair_use_events",
      "email",
      "name",
      "subscription.plan",
    ],
  });
  if (auditFailure) return auditFailure;

  try {
    const db = getDb();

    // Fetch state
    const stateDoc = await db
      .collection("users")
      .doc(uid)
      .collection("fair_use_state")
      .doc("current")
      .get();
    const state = stateDoc.exists ? stateDoc.data() : {};

    // Fetch events (newest first, limit 50)
    const eventsSnapshot = await db
      .collection("users")
      .doc(uid)
      .collection("fair_use_events")
      .orderBy("created_at", "desc")
      .limit(50)
      .get();

    const visibleEvents = await withoutDeletedEvidence(
      db.collection("users").doc(uid),
      eventsSnapshot.docs.map((doc) => ({ ...doc.data(), id: doc.id }))
    );
    const events = visibleEvents.map((data: FirebaseFirestore.DocumentData) => {
      return {
        ...data,
        created_at:
          data.created_at?.toDate?.()?.toISOString() || data.created_at,
        resolved_at:
          data.resolved_at?.toDate?.()?.toISOString() || data.resolved_at,
      };
    });

    // Fetch basic user profile
    const userDoc = await db.collection("users").doc(uid).get();
    const userData = userDoc.exists ? userDoc.data() : {};
    const profile = {
      email: userData?.email || "",
      name: userData?.name || "",
      subscription_plan: userData?.subscription?.plan || "basic",
    };

    // Serialize timestamps in state
    const serializedState: Record<string, unknown> = {};
    if (state) {
      for (const [key, value] of Object.entries(state)) {
        if (value && typeof value === "object" && "toDate" in value) {
          serializedState[key] = (value as { toDate: () => Date })
            .toDate()
            .toISOString();
        } else {
          serializedState[key] = value;
        }
      }
    }

    return authResult.json({ uid, state: serializedState, events, profile });
  } catch (error) {
    console.error("Error fetching user fair use detail:", error);
    return authResult.json(
      { error: "Failed to fetch user detail" },
      { status: 500 }
    );
  }
}
