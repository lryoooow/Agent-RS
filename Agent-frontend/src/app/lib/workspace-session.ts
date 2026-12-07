import type { ChatTurn } from "../types";
import type { LayerOverrideState, MapViewportState } from "./conversations-api";

const SESSION_PREFIX = "agent-rs.workspace-session.v1:";

export type WorkspaceSessionSnapshot = {
  conversationId: string | null;
  turns: ChatTurn[];
  activeImageryId: string | null;
  layerOverrides: Record<string, LayerOverrideState>;
  layerPanelOpen: boolean;
  mapViewport?: MapViewportState | null;
};

function keyFor(principalId: string | null | undefined): string {
  return `${SESSION_PREFIX}${principalId || "local-default"}`;
}

export function loadWorkspaceSession(
  principalId: string | null | undefined,
): WorkspaceSessionSnapshot | null {
  try {
    const raw = window.sessionStorage.getItem(keyFor(principalId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<WorkspaceSessionSnapshot> | null;
    if (!parsed || typeof parsed !== "object") return null;
    const turns = Array.isArray(parsed.turns) ? parsed.turns : [];
    const conversationId = typeof parsed.conversationId === "string" ? parsed.conversationId : null;
    const activeImageryId = typeof parsed.activeImageryId === "string" ? parsed.activeImageryId : null;
    if (turns.length === 0 && !conversationId && !activeImageryId) return null;
    return {
      conversationId,
      turns: turns.map((t) => ({ ...t, restored: true })),
      activeImageryId,
      layerOverrides:
        parsed.layerOverrides && typeof parsed.layerOverrides === "object"
          ? parsed.layerOverrides
          : {},
      layerPanelOpen: Boolean(parsed.layerPanelOpen),
      mapViewport: parsed.mapViewport ?? null,
    };
  } catch {
    return null;
  }
}

export function saveWorkspaceSession(
  principalId: string | null | undefined,
  snapshot: WorkspaceSessionSnapshot,
): void {
  try {
    if (
      snapshot.turns.length === 0 &&
      !snapshot.conversationId &&
      !snapshot.activeImageryId
    ) {
      window.sessionStorage.removeItem(keyFor(principalId));
      return;
    }
    window.sessionStorage.setItem(keyFor(principalId), JSON.stringify(snapshot));
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

export function clearWorkspaceSession(principalId: string | null | undefined): void {
  try {
    window.sessionStorage.removeItem(keyFor(principalId));
  } catch {
    // Ignore
  }
}
