import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import { OmiApiError } from "@/lib/services/omi-api/client";
import { reviewApp } from "@/lib/services/omi-api/apps";

export const dynamic = "force-dynamic"; // Necessary because we read headers

interface ReviewRequestBody {
  action: "approve" | "reject";
  uid: string;
  review_version: string;
}

export async function POST(
  request: NextRequest,
  props: { params: Promise<{ app_id: string }> }
) {
  const params = await props.params;
  const authResult = await requireScope(request, "apps:write");
  if (authResult instanceof NextResponse) return authResult;

  const { app_id } = params;
  if (!app_id) {
    return authResult.json({ error: "App ID is required" }, { status: 400 });
  }

  // Parse Request Body
  let requestBody: ReviewRequestBody;
  try {
    requestBody = await request.json();
  } catch (error) {
    return authResult.json({ error: "Invalid request body" }, { status: 400 });
  }

  const { action, uid, review_version } = requestBody ?? {};

  if (!action || (action !== "approve" && action !== "reject")) {
    return authResult.json(
      { error: 'Invalid action specified. Use "approve" or "reject".' },
      { status: 400 }
    );
  }

  if (
    typeof uid !== "string" ||
    !uid ||
    typeof review_version !== "string" ||
    !review_version
  ) {
    return authResult.json(
      { error: "Missing submission owner or version" },
      { status: 400 }
    );
  }

  try {
    await reviewApp(authResult.uid, app_id, action, uid, review_version);
    return authResult.json({
      message: action === "approve" ? "App approved" : "App rejected",
    });
  } catch (error) {
    const status = error instanceof OmiApiError ? error.status : 500;
    return authResult.json(
      {
        error:
          status === 409
            ? "Submission changed. Refresh before reviewing."
            : "Review failed.",
      },
      { status }
    );
  }
}
