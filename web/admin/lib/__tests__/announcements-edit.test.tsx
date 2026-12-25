import { createElement } from "react";
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

const state = vi.hoisted(() => ({
  announcement: {} as Record<string, unknown>,
  updateAnnouncement: vi.fn(
    async (_id: string, _data: Record<string, any>) => ({})
  ),
}));

vi.mock("@/hooks/useAnnouncements", () => ({
  useAnnouncements: () => ({
    announcements: [state.announcement],
    isLoading: false,
    error: null,
    createAnnouncement: vi.fn(),
    updateAnnouncement: state.updateAnnouncement,
    deleteAnnouncement: vi.fn(),
    toggleActive: vi.fn(),
  }),
}));
vi.mock("@/hooks/useAuthToken", () => ({
  useAuthFetch: () => ({ fetchWithAuth: vi.fn(), token: "t" }),
}));
vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), loading: vi.fn() },
}));

import AnnouncementsPage from "@/app/(protected)/dashboard/announcements/page";

const BASE = {
  id: "a1",
  type: "announcement",
  created_at: "2026-01-01T00:00:00Z",
  active: true,
  content: { title: "Hello", body: "World" },
};
const previousTz = process.env.TZ;

async function openEditor() {
  render(createElement(AnnouncementsPage));
  fireEvent.click(screen.getAllByRole("button", { name: "Edit Hello" })[0]);
  fireEvent.click(await screen.findByRole("button", { name: /display/i }));
  await waitFor(() => expect(timeInputs()).toHaveLength(2));
}
const timeInputs = () =>
  Array.from(
    document.querySelectorAll<HTMLInputElement>('input[type="datetime-local"]')
  );
async function save() {
  fireEvent.click(screen.getByRole("button", { name: /^(save|update)/i }));
  await waitFor(() => expect(state.updateAnnouncement).toHaveBeenCalled());
  return state.updateAnnouncement.mock.calls[0][1];
}

beforeAll(() => {
  process.env.TZ = "America/New_York";
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  );
});
afterAll(() => {
  if (previousTz === undefined) delete process.env.TZ;
  else process.env.TZ = previousTz;
});
beforeEach(() => state.updateAnnouncement.mockClear());
afterEach(cleanup);

describe("editing an announcement", () => {
  it("shows stored times as local time and saves them unchanged", async () => {
    state.announcement = {
      ...BASE,
      display: {
        start_at: "2026-01-10T15:00:00Z",
        expires_at: "2026-01-20T15:00:00Z",
      },
    };
    await openEditor();
    expect(timeInputs().map((i) => i.value)).toEqual([
      "2026-01-10T10:00",
      "2026-01-20T10:00",
    ]);
    const data = await save();
    expect(data.display.start_at).toBe("2026-01-10T15:00:00.000Z");
    expect(data.display.expires_at).toBe("2026-01-20T15:00:00.000Z");
  });

  it("clears targeting and the end date when their last field is emptied", async () => {
    state.announcement = {
      ...BASE,
      targeting: { trigger: "version_upgrade", device_models: ["Omi"] },
      display: { expires_at: "2026-01-20T15:00:00Z" },
    };
    await openEditor();
    fireEvent.change(timeInputs()[1], { target: { value: "" } });
    const data = await save();
    expect(data.display).toBeDefined();
    expect(data.display.expires_at).toBeUndefined();
    expect(data.expires_at).toBeNull();
    expect(data.targeting).toMatchObject({ device_models: ["Omi"] });
  });

  it("leaves the older root-level fields alone when there is nothing newer", async () => {
    state.announcement = {
      ...BASE,
      app_version: "1.0.0",
      expires_at: "2026-01-20T15:00:00Z",
    };
    await openEditor();
    const data = await save();
    expect(data.targeting).toBeUndefined();
    expect(data.display).toBeUndefined();
    expect(data.expires_at).toBeUndefined();
  });
});
