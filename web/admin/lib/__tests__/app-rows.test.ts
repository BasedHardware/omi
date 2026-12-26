// @vitest-environment node
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { DOCUMENT_ID, FakeFirestore } from "./support/fake-firestore";
import {
  adminRequest,
  decodeTestFirebaseToken,
  firebaseToken,
} from "./support/admin-request";

const state = vi.hoisted(() => ({ db: null as any, listed: [] as unknown[] }));
vi.mock("@/lib/firebase/admin", () => ({
  default: { firestore: { FieldPath: { documentId: () => DOCUMENT_ID } } },
  getDb: () => state.db,
  verifyFirebaseToken: async (token: string) => decodeTestFirebaseToken(token),
}));
vi.mock("@/lib/dev-auth", () => ({ DEV_BYPASS_ENABLED: false }));
vi.mock("@/lib/services/omi-api/apps", () => ({
  getApps: async () => state.listed,
  getUnapprovedApps: async () => state.listed,
}));

import { GET as appsGET } from "@/app/api/omi/apps/route";
import { GET as unapprovedGET } from "@/app/api/omi/apps/unapproved/route";
import { GET as detailsGET } from "@/app/api/omi/apps/[app_id]/details/route";
import { GET as privateAppsGET } from "@/app/api/omi/private-apps/route";
import { GET as summaryAppsGET } from "@/app/api/omi/summary-apps/route";

const written = {
  description: "MANAGED",
  persona_prompt: "MANAGED",
  chat_prompt: "MANAGED",
};
const APPS: Record<string, Record<string, unknown>> = {
  persona: { name: "a", capabilities: ["persona"], ...written },
  "with a prompt": { name: "b", capabilities: ["chat"], ...written },
  "with sources": {
    name: "c",
    private_sources: ["x"],
    description: "MANAGED",
  },
  // As the backend's lists send them: no prompt, no sources.
  "by capability alone": {
    name: "e",
    capabilities: ["persona"],
    description: "MANAGED",
  },
  "older, by its accounts": {
    name: "f",
    capabilities: ["chat"],
    connected_accounts: ["omi"],
    description: "MANAGED",
  },
  "older, by its category": {
    name: "g",
    category: "personality-emulation",
    description: "MANAGED",
  },
  ordinary: {
    name: "d",
    capabilities: ["chat"],
    category: "other",
    connected_accounts: [],
    description: "by its maker",
    chat_prompt: "by its maker",
  },
};

beforeEach(() => {
  state.db = new FakeFirestore();
  state.db.table("adminData").set("owner", { owner: true });
  state.listed = [];
  for (const [id, app] of Object.entries(APPS)) {
    const row = { private: true, deleted: false, ...app };
    state.db.table("plugins_data").set(id, row);
    state.listed.push({ id, ...row });
  }
  vi.stubEnv("NEXT_PUBLIC_OMI_API_URL", "https://backend.test");
  vi.stubEnv("OMI_API_SECRET_KEY", "test-secret");
  vi.stubGlobal("fetch", async () =>
    Response.json({ app_ids: Object.keys(APPS) })
  );
  vi.spyOn(console, "log").mockImplementation(() => {});
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const request = () => adminRequest(firebaseToken("owner"), "GET", "/x");
const details = async () =>
  Promise.all(
    Object.keys(APPS).map(async (app_id) => {
      const params = Promise.resolve({ app_id });
      const response = await detailsGET(request(), { params });
      return { id: app_id, ...(await response.json()) };
    })
  );
const list = (GET: (r: any) => Promise<Response>) => async () => {
  const response = await GET(request());
  expect(response.status).toBe(200);
  const body = await response.json();
  return body.apps ?? body;
};

it.each<[string, () => Promise<any[]>]>([
  ["apps", list(appsGET)],
  ["apps/unapproved", list(unapprovedGET)],
  ["apps/[app_id]/details", details],
  ["private-apps", list(privateAppsGET)],
  ["summary-apps", list(summaryAppsGET)],
])("%s returns what app makers wrote", async (_route, read) => {
  const apps = await read();
  expect(apps.map((app) => app.name).sort()).toEqual("abcdefg".split(""));
  expect(JSON.stringify(apps)).not.toContain("MANAGED");
  expect(apps.find((app) => app.name === "d")).toMatchObject(APPS.ordinary);
});
