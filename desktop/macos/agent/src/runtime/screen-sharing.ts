import type { ContextSnapshotProjection, ContextSourceOutcomeProjection } from "../protocol.js";

/**
 * "Screen Sharing in Chat", mirrored from the desktop app. The app sends the state before the
 * first message a changed switch could affect, so the kernel never has to guess.
 *
 * While the switch is off, screen text kept with earlier turns stays stored on this Mac but is
 * left out of everything a model receives. Files the user attached are not the screen and stay.
 */
let turnedOffAtMs: number | null = null;

export function setScreenSharingEnabled(enabled: boolean, nowMs = Date.now()): { turnedOff: boolean } {
  const turnedOff = !enabled && turnedOffAtMs === null;
  if (enabled) turnedOffAtMs = null;
  else if (turnedOff) turnedOffAtMs = nowMs;
  return { turnedOff };
}

export function isScreenSharingEnabled(): boolean {
  return turnedOffAtMs === null;
}

/** Added to evidence tool results so the answer says why screen text is missing. */
export function screenTextLeftOutNote(): { note?: string } {
  return isScreenSharingEnabled()
    ? {}
    : { note: "Screen Sharing in Chat is turned off, so text from the screen is left out. Do not guess it." };
}

/** Whether a model may see evidence of this kind right now. */
export function mayShareEvidenceKind(kind: string): boolean {
  return isScreenSharingEnabled() || kind === "document" || kind === "attachment";
}

type RecentTurn = ContextSnapshotProjection["recentTurns"][number];

export function shareableTurn(turn: RecentTurn): RecentTurn {
  if (isScreenSharingEnabled()) return turn;
  const { screenContext: _screenContext, evidence, evidenceReadRequired: _readRequired, ...rest } = turn;
  const kept = (evidence ?? []).filter((item) => mayShareEvidenceKind(item.kind));
  return {
    ...rest,
    ...(kept.length > 0 ? { evidence: kept } : {}),
    ...(kept.some((item) => item.fullReadRequired) ? { evidenceReadRequired: true } : {}),
  };
}

/** A screen source captured before the switch went off is not reused after it. The app still
 * writes one afterwards to say why there is no picture, and that one has to reach the model. */
export function shareableSource(source: ContextSourceOutcomeProjection): ContextSourceOutcomeProjection {
  if (source.source !== "screen" || turnedOffAtMs === null || source.capturedAtMs >= turnedOffAtMs) return source;
  return { ...source, outcome: "redacted", payload: {} };
}
