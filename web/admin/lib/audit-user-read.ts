import { NextResponse, type NextRequest } from "next/server";
import type { AdminIdentity } from "@/lib/auth";
import { getDb } from "@/lib/firebase/admin";

/**
 * User-data read audit trail. Separate from `adminAuditLog` (team and roster
 * changes), which team:read callers and the agent service account can list.
 */
export const USER_READ_AUDIT_COLLECTION = "adminUserReadAuditLog";

const MAX_REASON_LENGTH = 200;

export interface UserReadAuditEntry {
  timestamp: string;
  action: "user_data.read";
  actor: { uid: string; email: string | null };
  /** Null for a sweep across many users (Chat Lab sampling). */
  targetUid: string | null;
  /** Route pattern and the field names it read, never values. */
  route: string;
  fieldsAccessed: string[];
  reason?: string;
}

/** Admin-typed `?reason=`: control characters dropped, whitespace collapsed, capped. */
export function sanitizeReason(raw: string | null | undefined) {
  if (!raw) return undefined;
  const clean = raw
    .replace(/[\u0000-\u001f\u007f]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, MAX_REASON_LENGTH);
  return clean || undefined;
}

/**
 * Records a `user_data.read` entry in `adminUserReadAuditLog` before a route
 * reads end-user data. Fail closed: when the write fails the caller gets the
 * 500 this returns and must read nothing. The entry carries who read which
 * fields of whose account, never the data itself.
 */
export async function auditUserDataRead(
  request: NextRequest,
  identity: AdminIdentity,
  input: { route: string; targetUid: string | null; fieldsAccessed: string[] }
): Promise<NextResponse | null> {
  const entry: UserReadAuditEntry = {
    timestamp: new Date().toISOString(),
    action: "user_data.read",
    actor: { uid: identity.uid, email: identity.email ?? null },
    targetUid: input.targetUid,
    route: input.route,
    fieldsAccessed: input.fieldsAccessed,
  };
  const reason = sanitizeReason(request.nextUrl?.searchParams.get("reason"));
  if (reason) entry.reason = reason;
  try {
    await getDb().collection(USER_READ_AUDIT_COLLECTION).doc().set(entry);
    return null;
  } catch (error) {
    console.error("[audit] user_data.read write failed:", error);
    return identity.json(
      { error: "Could not record the audit entry; no user data was read." },
      { status: 500 }
    );
  }
}
