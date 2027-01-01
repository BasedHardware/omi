// @vitest-environment node
import { NextRequest, NextResponse } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const { scope, upstream } = vi.hoisted(() => {
  process.env.NEXT_PUBLIC_OMI_API_URL = "https://backend.test";
  process.env.OMI_API_SECRET_KEY = "test-catalog-key";
  return { scope: vi.fn(), upstream: vi.fn<typeof fetch>() };
});
vi.mock("@/lib/auth", () => ({ requireScope: scope }));

import { GET as list } from "@/app/api/omi/apps/route";
import { GET as stats } from "@/app/api/omi/apps/stats/route";
import { PATCH as popular } from "@/app/api/omi/apps/[app_id]/popular/route";
import { POST as update } from "@/app/api/omi/apps/[app_id]/update/route";
import { reviewApp } from "@/lib/services/omi-api/apps";

const params = { params: Promise.resolve({ app_id: "app1" }) };
const url = "https://dashboard.test/api/omi/apps";

beforeEach(() => {
  scope.mockResolvedValue({ uid: "operator", json: NextResponse.json });
  vi.stubGlobal("fetch", upstream);
  upstream.mockImplementation(async () => Response.json([]));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

function expectAdminHeaders() {
  for (const [, init] of upstream.mock.calls) {
    const headers = new Headers(init?.headers);
    expect(headers.get("secret-key")).toBe("test-catalog-key");
    expect(headers.get("X-Admin-User")).toBe("operator");
    expect(headers.has("Authorization")).toBe(false);
    expect(init?.redirect).toBe("error");
  }
}

it("lists approved and pending apps, features and reviews using admin headers", async () => {
  const req = new NextRequest(url);
  expect((await list(req)).status).toBe(200);
  expect((await stats(req)).status).toBe(200);
  const patch = new NextRequest(url, {
    method: "PATCH",
    body: JSON.stringify({ value: true }),
  });
  expect((await popular(patch, params)).status).toBe(200);
  await reviewApp("operator", "app1", "approve", "owner", "v1");
  expect(upstream.mock.calls.map(([target]) => String(target))).toEqual([
    "https://backend.test/v1/admin/apps",
    "https://backend.test/v1/admin/apps",
    "https://backend.test/v1/apps/public/unapproved?review_versions=true",
    "https://backend.test/v1/apps/app1/popular?value=true",
    "https://backend.test/v1/apps/app1/approve?uid=owner&review_version=v1",
  ]);
  expectAdminHeaders();
});

it("keeps the authenticated operator separate from the expected owner", async () => {
  const body = new FormData();
  body.set("uid", "owner");
  body.set("name", "New name");
  body.set("private_sources", "allowed");
  body.set("image", new Blob(["image"]), "logo.png");
  const req = new NextRequest(url, { method: "POST", body });
  expect((await update(req, params)).status).toBe(200);
  expect(scope).toHaveBeenCalledWith(req, "apps:write");
  expectAdminHeaders();
  const [target, init] = upstream.mock.calls[0];
  expect(target).toBe("https://backend.test/v1/admin/apps/app1");
  expect(init?.method).toBe("PATCH");
  const sent = init?.body as FormData;
  expect(sent.get("owner_uid")).toBe("owner");
  expect(JSON.parse(String(sent.get("app_data")))).toEqual({
    name: "New name",
  });
  expect((sent.get("file") as File).name).toBe("logo.png");
});

it("never reaches the backend when the dashboard refuses access", async () => {
  scope.mockResolvedValue(NextResponse.json({}, { status: 403 }));
  const req = new NextRequest(url);
  expect((await list(req)).status).toBe(403);
  expect((await update(req, params)).status).toBe(403);
  expect(upstream).not.toHaveBeenCalled();
});
