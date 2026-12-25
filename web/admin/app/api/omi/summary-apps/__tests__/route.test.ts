import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getDb } from "@/lib/firebase/admin";
import { DELETE, PATCH, POST } from "../route";

vi.mock("@/lib/auth", async () => {
  const { testIdentity } = await import(
    "@/lib/__tests__/support/test-identity"
  );
  return { requireScope: vi.fn().mockResolvedValue(testIdentity()) };
});

vi.mock("@/lib/firebase/admin", () => ({ default: {}, getDb: vi.fn() }));

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset().mockResolvedValue(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("NEXT_PUBLIC_OMI_API_URL", "https://backend.test");
  vi.stubEnv("OMI_API_SECRET_KEY", "test-secret");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe.each([
  { method: "POST", handler: POST },
  { method: "DELETE", handler: DELETE },
])("$method /api/omi/summary-apps", ({ method, handler }) => {
  function request(body: unknown) {
    return new NextRequest("https://admin.test/api/omi/summary-apps", {
      method,
      body: JSON.stringify(body),
    });
  }

  it.each([
    ["my-app", "my-app"],
    ["folder/app?#", "folder%2Fapp%3F%23"],
  ])("sends the expected backend URL for app ID %j", async (appId, segment) => {
    const response = await handler(request({ appId }));

    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      `https://backend.test/v1/summary-app-ids/${segment}`,
      { method, headers: { "secret-key": "test-secret" } }
    );
  });

  it.each([
    null,
    {},
    { appId: null },
    { appId: "" },
    { appId: "." },
    { appId: ".." },
    { appId: 123 },
    { appId: true },
    { appId: ["my-app"] },
    { appId: { id: "my-app" } },
  ])("returns 400 for request body %j", async (body) => {
    const response = await handler(request(body));

    expect(response.status).toBe(400);
    await expect(response.json()).resolves.toEqual({
      error: "App ID is required",
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("PATCH /api/omi/summary-apps", () => {
  const update = vi.fn();

  function patch(app: object, body: object) {
    update.mockReset();
    vi.mocked(getDb).mockReturnValue({
      collection: () => ({
        doc: () => ({ get: async () => ({ data: () => app }), update }),
      }),
    } as any);
    return PATCH(
      new NextRequest("https://admin.test/api/omi/summary-apps", {
        method: "PATCH",
        body: JSON.stringify({ appId: "my-app", ...body }),
      })
    );
  }

  it.each([
    { capabilities: ["persona"] },
    { persona_prompt: "Be Ada." },
    { private_sources: "public_only" },
  ])("omits the persona description from the update %j", async (app) => {
    const response = await patch(app, { name: "Ada", description: "old" });

    expect(response.status).toBe(409);
    expect(update).not.toHaveBeenCalled();
  });

  it("still edits a persona when its description is unchanged", async () => {
    const app = { private_sources: "public_only", description: "old" };
    const response = await patch(app, { name: "Ada", description: "old" });

    expect(response.status).toBe(200);
    expect(update).toHaveBeenCalledExactlyOnceWith({ name: "Ada" });
  });

  it("still edits a summary app", async () => {
    const response = await patch(
      { capabilities: ["memories"] },
      { description: "new" }
    );

    expect(response.status).toBe(200);
    expect(update).toHaveBeenCalledExactlyOnceWith({ description: "new" });
  });
});
