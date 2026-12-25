import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The route reads its upstream URL and key at module load.
vi.hoisted(() => {
  process.env.NEXT_PUBLIC_OMI_API_URL = "https://backend.test";
  process.env.OMI_API_SECRET_KEY = "test-secret";
});

vi.mock("@/lib/auth", async () => {
  const { testIdentity } = await import(
    "@/lib/__tests__/support/test-identity"
  );
  return { requireScope: vi.fn().mockResolvedValue(testIdentity()) };
});

import { GET } from "../route";

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset().mockResolvedValue(new Response("[]", { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function request(query: string) {
  return new NextRequest(`https://admin.test/api/omi/announcements${query}`);
}

function upstream(): URLSearchParams {
  return new URL(fetchMock.mock.calls[0][0] as string).searchParams;
}

describe("GET /api/omi/announcements", () => {
  it.each([
    ["no filter", ""],
    ["a plain type", "?type=changelog"],
    ["a type with a space and a hash", "?type=release%20notes%23"],
    ["an active-only filter", "?active_only=true"],
  ])("passes %s through as the only query it was given", async (_, query) => {
    const response = await GET(request(query));

    expect(response.status).toBe(200);
    const sent = new URLSearchParams(query);
    if (sent.has("active_only")) sent.set("active_only", "true");
    expect(Array.from(upstream().keys())).toEqual(Array.from(sent.keys()));
    sent.forEach((value, key) => {
      expect(upstream().get(key)).toBe(value);
    });
  });

  it.each([
    "?type=changelog%26announcement_type%3Dfeature",
    "?type=changelog%26active_only%3Dtrue",
    "?type=changelog%23fragment",
  ])("keeps a crafted type %j one value wide", async (query) => {
    const response = await GET(request(query));

    expect(response.status).toBe(200);
    expect(Array.from(upstream().keys())).toEqual(["type"]);
    expect(upstream().get("announcement_type")).toBeNull();
    expect(upstream().get("active_only")).toBeNull();
    const given = new URLSearchParams(query).get("type") as string;
    expect(upstream().get("type")).toBe(given);
  });
});
