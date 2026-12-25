import { NextRequest, NextResponse } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const { requireScope, redirect } = vi.hoisted(() => ({
  requireScope: vi.fn(),
  redirect: vi.fn((to: string) => {
    throw new Error(`redirect:${to}`);
  }),
}));
vi.mock("@/lib/auth", () => ({ requireScope }));
vi.mock("next/navigation", () => ({ redirect }));
vi.mock("@/lib/services/user-growth", () => ({
  getUserGrowthSeries: vi.fn(async () => ({})),
  sliceSeries: vi.fn(() => ({ totalUsers: 12 })),
}));

import { GET } from "@/app/api/public/user-growth/route";
import UsersPage from "@/app/users/page";

const get = () =>
  GET(new NextRequest("https://admin.test/api/public/user-growth?days=1"));

beforeEach(() => {
  requireScope.mockReset();
  requireScope.mockResolvedValue(
    NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  );
});
afterEach(() => vi.unstubAllEnvs());

it.each(["", "off", "true"])(
  "is closed when the switch is %j",
  async (value) => {
    vi.stubEnv("ADMIN_PUBLIC_USER_GROWTH", value);
    const response = await get();
    expect(response.status).toBe(401);
    expect(await response.json()).not.toHaveProperty("totalUsers");
    expect(() => UsersPage()).toThrow("redirect:/login");
  }
);

it("serves a signed-in admin without a shared cache", async () => {
  requireScope.mockResolvedValue({ json: NextResponse.json });
  const response = await get();
  expect(response.status).toBe(200);
  expect(response.headers.get("Cache-Control")).toBe("private, no-store");
});

it("opens to everyone when the switch is on", async () => {
  vi.stubEnv("ADMIN_PUBLIC_USER_GROWTH", "on");
  const response = await get();
  expect(response.status).toBe(200);
  expect(requireScope).not.toHaveBeenCalled();
  expect(() => UsersPage()).not.toThrow();
});
