import { createElement } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

const state = vi.hoisted(() => ({
  fetchWithAuth: vi.fn(async (_url: string, _init: RequestInit) =>
    Response.json({})
  ),
}));
vi.mock("@/hooks/useAuthToken", () => ({
  useAuthFetch: () => ({ fetchWithAuth: state.fetchWithAuth }),
}));
vi.mock("@/components/auth-provider", () => ({
  useAuth: () => ({ user: { uid: "u" } }),
}));

import { EditAppDrawer } from "@/components/dashboard/edit-app-drawer";
import { EditSummaryAppDrawer } from "@/components/dashboard/edit-summary-app-drawer";

beforeEach(() => state.fetchWithAuth.mockClear());
afterEach(cleanup);

/** Save the open form and return what it sends. */
async function save() {
  fireEvent.submit(document.querySelector("form")!);
  await waitFor(() => expect(state.fetchWithAuth).toHaveBeenCalledOnce());
  return state.fetchWithAuth.mock.calls[0][1].body;
}

const field = (id: string) =>
  document.getElementById(id) as HTMLTextAreaElement | null;

const editApp = (app: Record<string, unknown>) =>
  render(
    createElement(EditAppDrawer, {
      open: true,
      onClose: () => {},
      app: { id: "a", uid: "u", name: "App", ...app } as any,
    })
  );

it.each<[string, Record<string, unknown>]>([
  ["with the capability", { capabilities: ["persona"] }],
  ["that is older", { capabilities: [], connected_accounts: ["omi"] }],
])("saves a persona %s without the text it cannot show", async (_c, app) => {
  editApp(app);
  expect(field("description")!.placeholder).toBe("Written by Omi, not shown");
  const sent = (await save()) as FormData;
  expect(sent.get("name")).toBe("App");
  expect(sent.has("description")).toBe(false);
  expect(sent.has("persona_prompt")).toBe(false);
});

it("sends a persona prompt that was typed", async () => {
  editApp({ capabilities: ["persona"] });
  fireEvent.change(field("persona_prompt")!, { target: { value: "Be kind" } });
  expect(((await save()) as FormData).get("persona_prompt")).toBe("Be kind");
});

it("sends the description of an ordinary app", async () => {
  editApp({ capabilities: ["chat"], description: "by its maker" });
  expect(field("description")!.placeholder).toBe("");
  const sent = (await save()) as FormData;
  expect(sent.get("description")).toBe("by its maker");
});

it.each<[string, string | undefined]>([
  ["leaves out a description it was not given", undefined],
  ["sends the description it was given", "by its maker"],
])("the summary form %s", async (_case, description) => {
  render(
    createElement(EditSummaryAppDrawer, {
      isOpen: true,
      onClose: () => {},
      onSave: () => {},
      app: { id: "a", name: "App", description, memory_prompt: "p" },
    })
  );
  expect(!!screen.queryByLabelText("Description")).toBe(!!description);
  const sent = JSON.parse((await save()) as string);
  expect(sent).toEqual({
    appId: "a",
    name: "App",
    memory_prompt: "p",
    ...(description && { description }),
  });
});
