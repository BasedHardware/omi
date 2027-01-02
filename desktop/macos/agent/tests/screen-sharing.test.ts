import { mkdtempSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

import { afterEach, describe, expect, it } from "vitest";

import { buildContextSnapshot, renderContextSnapshot, updateContextSource } from "../src/runtime/context-snapshot.js";
import {
  attachJournalEvidence,
  readConversationEvidence,
  recordJournalTurn,
  searchConversationEvidence,
} from "../src/runtime/conversation-journal.js";
import { screenTextLeftOutNote, setScreenSharingEnabled } from "../src/runtime/screen-sharing.js";
import { resolveSurfaceSession } from "../src/runtime/surface-session.js";
import { createKernelHarness } from "./kernel-fakes.js";

const roots: string[] = [];
const ownerId = "owner";

afterEach(() => {
  setScreenSharingEnabled(true);
  while (roots.length) rmSync(roots.pop()!, { recursive: true, force: true });
});

/** One earlier voice turn that kept screen text and a screen body, plus a file the user attached. */
function fixture() {
  const root = mkdtempSync(join(tmpdir(), "omi-screen-sharing-"));
  roots.push(root);
  const { store, kernel, adapter } = createKernelHarness(join(root, "agent.sqlite"), "fake");
  const surface = resolveSurfaceSession(store, {
    ownerId,
    surfaceRef: { surfaceKind: "main_chat", externalRefKind: "chat", externalRefId: "default" },
    defaultAdapterId: "fake",
  }, () => 1);
  recordJournalTurn(store, {
    ownerId, conversationId: surface.conversationId, turnId: "voice-turn",
    role: "user", surfaceKind: "main_chat", origin: "realtime_voice", status: "completed",
    content: "what am I reading?", contentBlocks: [], createdAtMs: 1,
    metadataJson: JSON.stringify({ screen_context: "Orchid ledger page" }),
  });
  for (const [id, kind, bodyText] of [
    ["screen-1", "screen", "Orchid ledger total 4417"],
    ["file-1", "attachment", "Orchid contract from the attached file"],
  ] as const) {
    attachJournalEvidence(store, {
      ownerId, conversationId: surface.conversationId, turnId: "voice-turn",
      evidence: {
        id, kind, title: id, capturedAtMs: 1,
        availability: "available", extractionCompleteness: "complete", bodyText,
      },
    });
  }
  const snapshot = () => buildContextSnapshot(store, surface.agentSessionId, ownerId, 10);
  const search = () => searchConversationEvidence(store, {
    ownerId, conversationId: surface.conversationId, query: "orchid",
  }).matches.map((match) => match.evidenceId).sort();
  const read = (evidenceId: string) => readConversationEvidence(store, {
    ownerId, conversationId: surface.conversationId, turnId: "voice-turn", evidenceId,
  });
  return { store, kernel, adapter, surface, snapshot, search, read };
}

describe("Screen Sharing in Chat in the kernel", () => {
  it("leaves screen text of earlier turns out of the context while the switch is off, and keeps it stored", () => {
    const { store, snapshot } = fixture();
    const on = snapshot();
    expect(on.recentTurns[0]?.screenContext).toBe("Orchid ledger page");
    expect(on.recentTurns[0]?.evidence?.map((item) => item.evidenceId)).toEqual(["screen-1", "file-1"]);

    setScreenSharingEnabled(false);
    const off = snapshot();
    expect(off.recentTurns[0]?.content).toBe("what am I reading?");
    expect(off.recentTurns[0]).not.toHaveProperty("screenContext");
    expect(off.recentTurns[0]?.evidence?.map((item) => item.evidenceId)).toEqual(["file-1"]);
    for (const surfaceKind of ["main_chat", "realtime_voice"]) {
      const rendered = renderContextSnapshot(off, surfaceKind, "coordinator");
      expect(rendered).not.toContain("Orchid ledger");
      expect(rendered).toContain("Orchid contract from the attached file");
    }
    expect(off.version).not.toBe(on.version);

    setScreenSharingEnabled(true);
    expect(snapshot().recentTurns).toEqual(on.recentTurns);
    store.close();
  });

  it("neither finds nor reads a screen body while the switch is off, but still serves attached files", () => {
    const { store, search, read } = fixture();
    expect(search()).toEqual(["file-1", "screen-1"]);
    expect(read("screen-1")?.chunk).toContain("4417");
    expect(screenTextLeftOutNote()).toEqual({});

    setScreenSharingEnabled(false);
    expect(search()).toEqual(["file-1"]);
    expect(read("screen-1")).toBeNull();
    expect(read("file-1")?.chunk).toContain("Orchid contract");
    expect(screenTextLeftOutNote().note).toContain("Screen Sharing in Chat is turned off");
    store.close();
  });

  it("drops a screen source from before the switch went off and keeps the reason sent after it", () => {
    const { store, surface, snapshot } = fixture();
    const write = (capturedAtMs: number, payload: Record<string, unknown>) => updateContextSource(store, {
      ownerId, sessionId: surface.agentSessionId, source: "screen", sourceRevision: `r${capturedAtMs}`,
      outcome: "available", capturedAtMs, payload,
    }, capturedAtMs);
    const screen = () => snapshot().sourceOutcomes.find((source) => source.source === "screen");

    write(5, { app: "Orchid ledger" });
    expect(screen()?.payload).toEqual({ app: "Orchid ledger" });
    setScreenSharingEnabled(false, 6);
    expect(screen()).toMatchObject({ outcome: "redacted", payload: {} });
    write(7, { reason: "sharing_off" });
    expect(screen()).toMatchObject({ outcome: "available", payload: { reason: "sharing_off" } });
    store.close();
  });

  it("ends live bindings when the switch goes off, because they would repeat earlier prompts", async () => {
    const { store, kernel } = fixture();
    await kernel.executeRun({
      ownerId, surfaceKind: "main_chat", externalRefKind: "chat", externalRefId: "default",
      defaultAdapterId: "fake", clientId: "client", requestId: "request-1", prompt: "hello",
    });
    const active = () => store.allRows("SELECT binding_id FROM adapter_bindings WHERE status = 'active'").length;
    expect(active()).toBe(1);

    kernel.setScreenSharingEnabled(true);
    expect(active()).toBe(1);
    kernel.setScreenSharingEnabled(false);
    expect(active()).toBe(0);
    store.close();
  });
});
