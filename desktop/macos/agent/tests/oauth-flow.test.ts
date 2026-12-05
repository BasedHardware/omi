import { execFileSync, execSync } from "child_process";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { afterEach, expect, it, vi } from "vitest";
import { startOAuthFlow } from "../src/oauth-flow.js";

vi.mock("child_process", () => ({ execFileSync: vi.fn(), execSync: vi.fn() }));

vi.mock("https", () => ({
  request: (_options: unknown, callback: (response: PassThrough & { statusCode: number }) => void) =>
    Object.assign(new EventEmitter(), {
      write: vi.fn(),
      end: () => {
        const response = Object.assign(new PassThrough(), { statusCode: 200 });
        callback(response);
        response.end(JSON.stringify({ access_token: "access-token", refresh_token: "refresh-token" }));
      },
    }),
}));

const keychainItem = ["-a", "Test Account", "-s", "Claude Code-credentials"];
const password = JSON.stringify({
  claudeAiOauth: {
    accessToken: "access-token",
    refreshToken: "refresh-token",
    expiresAt: null,
    scopes: ["user:inference"],
  },
});
const execOptions = { stdio: "pipe", shell: false };

afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllEnvs();
});

async function completeOAuth(logErr = vi.fn()) {
  vi.stubEnv("USER", "Test Account");
  const flow = await startOAuthFlow(logErr);
  const authUrl = new URL(flow.authUrl);
  const callbackUrl = new URL(authUrl.searchParams.get("redirect_uri")!);
  callbackUrl.searchParams.set("state", authUrl.searchParams.get("state")!);
  callbackUrl.searchParams.set("code", "test-code");

  const response = await fetch(callbackUrl, { redirect: "manual" });
  expect(response.status).toBe(302);
  await expect(flow.complete).resolves.toMatchObject({
    accessToken: "access-token",
    refreshToken: "refresh-token",
  });
  expect(execSync).not.toHaveBeenCalled();
}

it("upserts the keychain item using argv without a shell", async () => {
  await completeOAuth();

  expect(execFileSync).toHaveBeenCalledExactlyOnceWith(
    "security",
    ["add-generic-password", "-U", ...keychainItem, "-w", password],
    execOptions
  );
});

it("deletes and adds the same keychain item using argv if the upsert fails", async () => {
  vi.mocked(execFileSync)
    .mockImplementationOnce(() => {
      throw new Error("Upsert failed");
    })
    .mockImplementationOnce(() => {
      throw new Error("Item not found");
    });

  await completeOAuth();

  expect(execFileSync).toHaveBeenCalledTimes(3);
  expect(execFileSync).toHaveBeenNthCalledWith(
    2,
    "security",
    ["delete-generic-password", ...keychainItem],
    execOptions
  );
  expect(execFileSync).toHaveBeenNthCalledWith(
    3,
    "security",
    ["add-generic-password", ...keychainItem, "-w", password],
    execOptions
  );
});

it("does not log keychain write errors, which carry the credential argv", async () => {
  vi.mocked(execFileSync).mockImplementation((_file, args) => {
    throw new Error(`Command failed: security ${(args as string[]).join(" ")}`);
  });
  const logErr = vi.fn();

  await completeOAuth(logErr);

  const logged = logErr.mock.calls.map((call) => String(call[0])).join("\n");
  expect(logged).toContain("Failed to store credentials in macOS Keychain");
  expect(logged).not.toContain("access-token");
  expect(logged).not.toContain("refresh-token");
});
