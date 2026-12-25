import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";

const state = vi.hoisted(() => ({ fetch: vi.fn(), invite: vi.fn() }));
vi.mock("@/hooks/useAuthToken", () => ({
  useAuthFetch: () => ({ fetchWithAuth: state.fetch, token: "t" }),
}));
vi.mock("@/lib/services/invitation", () => ({
  sendOrganizationInvitation: state.invite,
}));

import { useOrganizations } from "@/hooks/useOrganizations";

const json = (body: unknown, ok = true) => ({ ok, json: async () => body });
const NEW_ORG = {
  organisation_name: "New",
  admin_name: "Ann",
  admin_email: "ann@example.com",
};

async function loaded() {
  const hook = renderHook(() => useOrganizations());
  await waitFor(() => expect(hook.result.current.loading).toBe(false));
  return hook;
}

beforeEach(() => {
  state.invite.mockReset().mockResolvedValue({});
  state.fetch
    .mockReset()
    .mockImplementation(async (url: string, init?: { method: string }) => {
      if (!init) return json({ organizations: [{ id: "org1" }] });
      return init.method === "POST"
        ? json({ organization: { id: "org2" } })
        : json({ error: "Refused" }, false);
    });
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(console, "log").mockImplementation(() => {});
});
afterEach(cleanup);

describe("useOrganizations", () => {
  it("throws a refused change without turning it into a page error", async () => {
    const { result } = await loaded();
    await act(async () => {
      await expect(
        result.current.updateOrganization("org1", { website: "x" })
      ).rejects.toThrow("Refused");
      await expect(
        result.current.toggleOrganizationStatus("org1", false)
      ).rejects.toThrow("Refused");
    });
    expect(result.current.error).toBeNull();
    expect(result.current.organizations).toHaveLength(1);
  });

  it("says whether the invitation went out", async () => {
    const { result } = await loaded();
    let created: any;
    await act(async () => {
      created = await result.current.createOrganization(NEW_ORG);
    });
    expect(created.invitationSent).toBe(true);

    state.invite.mockRejectedValue(new Error("mail is down"));
    await act(async () => {
      created = await result.current.createOrganization(NEW_ORG);
    });
    expect(created.invitationSent).toBe(false);
  });
});
