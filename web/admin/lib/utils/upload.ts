import type { useAuthFetch } from "@/hooks/useAuthToken";

export const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
const IMAGE_TYPES = ["image/jpeg", "image/png", "image/gif", "image/webp"];

export async function uploadImage(
  fetchWithAuth: ReturnType<typeof useAuthFetch>["fetchWithAuth"],
  file: File,
  folder: "features" | "general"
): Promise<string> {
  const response = await fetchWithAuth(
    `/api/omi/announcement-images?folder=${folder}`,
    {
      method: "POST",
      headers: { "Content-Type": file.type },
      body: file,
    }
  );
  if (!response.ok) {
    throw new Error(`Failed to upload image (HTTP ${response.status})`);
  }
  return (await response.json()).url;
}

export function isValidImage(file: Pick<File, "type">): boolean {
  return IMAGE_TYPES.includes(file.type);
}

export function isValidFileSize(
  file: File,
  maxSizeMB = MAX_IMAGE_BYTES / (1024 * 1024)
): boolean {
  return file.size <= maxSizeMB * 1024 * 1024;
}
