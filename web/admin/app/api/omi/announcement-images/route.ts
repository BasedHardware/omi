import { randomUUID } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import { getAdminStorageBucket } from "@/lib/firebase/admin";
import { isValidImage, MAX_IMAGE_BYTES } from "@/lib/utils/upload";

function matchesImageType(bytes: Buffer, type: string): boolean {
  switch (type) {
    case "image/jpeg":
      return bytes.subarray(0, 3).equals(Buffer.from([0xff, 0xd8, 0xff]));
    case "image/png":
      return bytes
        .subarray(0, 8)
        .equals(Buffer.from("89504e470d0a1a0a", "hex"));
    case "image/gif":
      return ["GIF87a", "GIF89a"].includes(bytes.toString("latin1", 0, 6));
    case "image/webp":
      return (
        bytes.toString("latin1", 0, 4) === "RIFF" &&
        bytes.toString("latin1", 8, 12) === "WEBP"
      );
    default:
      return false;
  }
}

export async function POST(request: NextRequest) {
  const identity = await requireScope(request, "content:write");
  if (identity instanceof NextResponse) return identity;

  const folder = request.nextUrl.searchParams.get("folder");
  if (folder !== "features" && folder !== "general") {
    return identity.json(
      { error: "Invalid announcement folder" },
      { status: 400 }
    );
  }
  const type = request.headers.get("content-type") || "";
  if (!isValidImage({ type })) {
    return identity.json({ error: "Unsupported image type" }, { status: 415 });
  }
  if (!request.body) {
    return identity.json({ error: "Missing image" }, { status: 400 });
  }

  try {
    const reader = request.body.getReader();
    const chunks: Uint8Array[] = [];
    let size = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_IMAGE_BYTES) {
        await reader.cancel();
        return identity.json({ error: "Image exceeds 5 MB" }, { status: 413 });
      }
      chunks.push(value);
    }
    const bytes = Buffer.concat(chunks, size);
    if (!matchesImageType(bytes, type)) {
      return identity.json({ error: "Invalid image format" }, { status: 415 });
    }

    const bucket = getAdminStorageBucket();
    const object = bucket.file(
      `announcements/${folder}/${randomUUID()}.${type.slice("image/".length)}`
    );
    const token = randomUUID();
    await object.save(bytes, {
      resumable: false,
      preconditionOpts: { ifGenerationMatch: 0 },
      metadata: {
        contentType: type,
        metadata: { firebaseStorageDownloadTokens: token },
      },
    });
    // The download token is created with the object, so returning its URL needs only create access.
    const origin =
      process.env.STORAGE_EMULATOR_HOST ||
      "https://firebasestorage.googleapis.com";
    const url = `${origin}/v0/b/${bucket.name}/o/${encodeURIComponent(
      object.name
    )}?alt=media&token=${token}`;
    return identity.json({ url });
  } catch {
    return identity.json({ error: "Failed to upload image" }, { status: 500 });
  }
}
