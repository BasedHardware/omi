import { NextRequest, NextResponse } from "next/server";
import { beforeEach, expect, it, vi } from "vitest";

vi.mock("@/lib/auth", () => ({
  requireScope: async () => ({ uid: "admin", json: NextResponse.json }),
}));
vi.mock("@/lib/services/omi-api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/services/omi-api/client")>()),
  default: vi.fn(),
}));

import client, { OmiApiError } from "@/lib/services/omi-api/client";
import { getUnapprovedApps } from "@/lib/services/omi-api/apps";
import { POST } from "@/app/api/omi/apps/[app_id]/review/route";

const submission = { uid: "creator+one", review_version: "time:2:3" };
const decide = (body: object) =>
  POST(
    new NextRequest("https://example.invalid/review", {
      method: "POST",
      body: JSON.stringify(body),
    }),
    { params: Promise.resolve({ app_id: "one" }) }
  );

beforeEach(() => {
  vi.resetAllMocks();
});

it.each(["approve", "reject"])(
  "binds %s to the displayed owner and version",
  async (action) => {
    vi.mocked(client).mockResolvedValueOnce([submission]);
    const [row] = await getUnapprovedApps("admin");
    expect(client).toHaveBeenCalledWith(
      "/v1/apps/public/unapproved?review_versions=true",
      "admin",
      { cache: "no-store" }
    );
    expect((await decide({ ...row, action })).status).toBe(200);
    expect(client).toHaveBeenLastCalledWith(
      `/v1/apps/one/${action}?uid=creator%2Bone&review_version=time%3A2%3A3`,
      "admin",
      { method: "PUT" }
    );
  }
);

it("refuses missing versions and never retries a stale decision on newer content", async () => {
  expect((await decide({ action: "approve", uid: "creator" })).status).toBe(
    400
  );
  expect(client).not.toHaveBeenCalled();
  vi.mocked(client).mockRejectedValueOnce(new OmiApiError("changed", 409));
  expect((await decide({ action: "approve", ...submission })).status).toBe(409);
  expect(client).toHaveBeenCalledTimes(1);
});
