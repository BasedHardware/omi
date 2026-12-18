import { describe, it, expect, vi } from "vitest";
import { uploadImage, isValidImage, isValidFileSize } from "../upload";

describe("upload utils", () => {
  it.each(["features", "general"] as const)(
    "posts the selected image to the %s endpoint and returns its URL",
    async (folder) => {
      const file = new File(["synthetic"], "qa.png", { type: "image/png" });
      const url = "https://example.test/qa.png";
      const fetchWithAuth = vi.fn().mockResolvedValue(Response.json({ url }));
      expect(await uploadImage(fetchWithAuth, file, folder)).toBe(url);
      expect(fetchWithAuth).toHaveBeenCalledWith(
        `/api/omi/announcement-images?folder=${folder}`,
        {
          method: "POST",
          headers: { "Content-Type": file.type },
          body: file,
        }
      );
    }
  );

  it("propagates a denied upload to the form", async () => {
    const fetchWithAuth = vi
      .fn()
      .mockResolvedValue(new Response(null, { status: 403 }));
    await expect(
      uploadImage(fetchWithAuth, new File([], "qa.png"), "general")
    ).rejects.toThrow("403");
  });

  describe("isValidImage", () => {
    it("should return true for valid image types", () => {
      expect(
        isValidImage(new File([], "test.jpg", { type: "image/jpeg" }))
      ).toBe(true);
      expect(
        isValidImage(new File([], "test.png", { type: "image/png" }))
      ).toBe(true);
      expect(
        isValidImage(new File([], "test.gif", { type: "image/gif" }))
      ).toBe(true);
      expect(
        isValidImage(new File([], "test.webp", { type: "image/webp" }))
      ).toBe(true);
    });

    it("should return false for invalid image types", () => {
      expect(
        isValidImage(new File([], "test.pdf", { type: "application/pdf" }))
      ).toBe(false);
      expect(
        isValidImage(new File([], "test.txt", { type: "text/plain" }))
      ).toBe(false);
      expect(
        isValidImage(new File([], "test.mp4", { type: "video/mp4" }))
      ).toBe(false);
      expect(isValidImage(new File([], "test", { type: "" }))).toBe(false);
    });
  });

  describe("isValidFileSize", () => {
    it("should return true for file size under the limit", () => {
      // 1 MB
      const file = new File([new ArrayBuffer(1024 * 1024)], "test.jpg");
      expect(isValidFileSize(file)).toBe(true);
    });

    it("should return true for file size exactly at the default limit", () => {
      // 5 MB
      const file = new File([new ArrayBuffer(5 * 1024 * 1024)], "test.jpg");
      expect(isValidFileSize(file)).toBe(true);
    });

    it("should return false for file size exceeding the default limit", () => {
      // 5.1 MB
      const file = new File([new ArrayBuffer(5.1 * 1024 * 1024)], "test.jpg");
      expect(isValidFileSize(file)).toBe(false);
    });

    it("should respect custom maxSizeMB limit", () => {
      // 2 MB file with 1 MB limit should fail
      const file1 = new File([new ArrayBuffer(2 * 1024 * 1024)], "test.jpg");
      expect(isValidFileSize(file1, 1)).toBe(false);

      // 2 MB file with 3 MB limit should pass
      const file2 = new File([new ArrayBuffer(2 * 1024 * 1024)], "test.jpg");
      expect(isValidFileSize(file2, 3)).toBe(true);

      // Exactly at custom limit
      const file3 = new File([new ArrayBuffer(2 * 1024 * 1024)], "test.jpg");
      expect(isValidFileSize(file3, 2)).toBe(true);
    });
  });
});
