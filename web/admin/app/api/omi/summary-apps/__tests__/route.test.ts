import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DELETE, POST } from "../route";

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
