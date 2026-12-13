// @vitest-environment node
import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FakeFirestore } from "./support/fake-firestore";
import {
  decodeTestFirebaseToken,
  firebaseToken,
} from "./support/admin-request";
import { POST } from "@/app/api/omi/announcement-images/route";
import { MAX_IMAGE_BYTES } from "@/lib/utils/upload";

const { save, getBucket } = vi.hoisted(() => ({
  save: vi.fn(),
  getBucket: vi.fn(),
}));
let db: FakeFirestore;
vi.mock("@/lib/firebase/admin", () => ({
  getDb: () => db,
  verifyFirebaseToken: async (token: string) => decodeTestFirebaseToken(token),
  getAdminStorageBucket: getBucket,
}));
vi.mock("@/lib/dev-auth", () => ({ DEV_BYPASS_ENABLED: false }));

const png = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/h1sAAAAASUVORK5CYII=",
  "base64"
);
function upload(
  folder: string,
  bytes: Buffer,
  type = "image/png",
  uid = "editor"
) {
  return POST(
    new NextRequest(
      `http://localhost/api/omi/announcement-images?folder=${folder}`,
      {
        method: "POST",
        body: bytes,
        headers: {
          "Content-Type": type,
          Authorization: `Bearer ${firebaseToken(uid)}`,
        },
      }
    )
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  db = new FakeFirestore();
  db.table("adminData").set("editor", {
    accessRole: "viewer",
    scopeOverrides: { grant: ["content:write"] },
  });
  db.table("adminData").set("reader", { accessRole: "viewer" });
  getBucket.mockReturnValue({
    name: "qa-bucket",
    file: (name: string) => ({ name, save }),
  });
});

describe("announcement image uploads", () => {
  it.each(["features", "general"])(
    "returns a tokenized URL for the new object in %s",
    async (folder) => {
      const res = await upload(folder, png);
      expect(res.status).toBe(200);
      const url = new URL((await res.json()).url);
      expect(decodeURIComponent(url.pathname)).toMatch(
        new RegExp(
          `^/v0/b/qa-bucket/o/announcements/${folder}/[a-f0-9-]+\\.png$`
        )
      );
      expect(url.searchParams.get("alt")).toBe("media");
      const token = url.searchParams.get("token");
      expect(token).toBeTruthy();
      expect(save).toHaveBeenCalledWith(
        png,
        expect.objectContaining({
          preconditionOpts: { ifGenerationMatch: 0 },
          metadata: {
            contentType: "image/png",
            metadata: { firebaseStorageDownloadTokens: token },
          },
        })
      );
    }
  );

  it("requires content:write before accessing storage", async () => {
    expect((await upload("general", png, "image/png", "reader")).status).toBe(
      403
    );
    expect(getBucket).not.toHaveBeenCalled();
  });

  it("accepts exactly 5 MiB and rejects an extra byte", async () => {
    const bytes = Buffer.alloc(MAX_IMAGE_BYTES);
    png.copy(bytes);
    expect((await upload("features", bytes)).status).toBe(200);
    expect(
      (await upload("features", Buffer.concat([bytes, Buffer.alloc(1)]))).status
    ).toBe(413);
    expect(save).toHaveBeenCalledTimes(1);
  });

  it("rejects an unknown folder, unsupported type or mismatched bytes", async () => {
    expect((await upload("other", png)).status).toBe(400);
    expect((await upload("features", png, "text/plain")).status).toBe(415);
    expect((await upload("features", png, "image/jpeg")).status).toBe(415);
    expect(getBucket).not.toHaveBeenCalled();
  });

  it("does not return a URL if storage fails", async () => {
    save.mockRejectedValueOnce(new Error("storage unavailable"));
    const res = await upload("general", png);
    expect(res.status).toBe(500);
    expect(await res.json()).toEqual({ error: "Failed to upload image" });
  });
});
