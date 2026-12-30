import { isValidPostId } from "../api";
import type { CommentReplyTarget } from "../types";

const DRAFT_STORAGE_PREFIX = "comment-draft-v1:";

export interface CommentDraft {
  content: string;
  replyTarget: CommentReplyTarget | null;
}

function draftStorageKey(postId: number): string | null {
  return isValidPostId(postId) ? `${DRAFT_STORAGE_PREFIX}${postId}` : null;
}

function normalizeReplyTarget(raw: unknown): CommentReplyTarget | null {
  if (!raw || typeof raw !== "object") {
    return null;
  }

  const candidate = raw as Partial<CommentReplyTarget>;
  if (
    typeof candidate.id !== "number" ||
    !isValidPostId(candidate.id) ||
    typeof candidate.rootId !== "number" ||
    !isValidPostId(candidate.rootId) ||
    typeof candidate.floorLabel !== "string" ||
    typeof candidate.guestName !== "string"
  ) {
    return null;
  }

  return {
    id: candidate.id,
    rootId: candidate.rootId,
    floorLabel: candidate.floorLabel,
    guestName: candidate.guestName,
  };
}

export function readCommentDraft(postId: number): CommentDraft | null {
  const key = draftStorageKey(postId);
  if (!key) {
    return null;
  }

  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) {
      return null;
    }

    const parsed = JSON.parse(raw) as Partial<CommentDraft> | null;
    if (!parsed || typeof parsed !== "object") {
      return null;
    }

    const content = typeof parsed.content === "string" ? parsed.content : "";
    const replyTarget = normalizeReplyTarget(parsed.replyTarget);
    if (!content && !replyTarget) {
      return null;
    }

    return { content, replyTarget };
  } catch {
    return null;
  }
}

export function writeCommentDraft(postId: number, draft: CommentDraft): void {
  const key = draftStorageKey(postId);
  if (!key) {
    return;
  }

  if (!draft.content && !draft.replyTarget) {
    clearCommentDraft(postId);
    return;
  }

  try {
    window.sessionStorage.setItem(key, JSON.stringify(draft));
  } catch {
    // Ignore storage errors (private mode / quota).
  }
}

export function saveDraftContent(postId: number, content: string): void {
  const current = readCommentDraft(postId);
  writeCommentDraft(postId, {
    content,
    replyTarget: current?.replyTarget ?? null,
  });
}

export function saveDraftReplyTarget(postId: number, replyTarget: CommentReplyTarget | null): void {
  const current = readCommentDraft(postId);
  writeCommentDraft(postId, {
    content: current?.content ?? "",
    replyTarget,
  });
}

export function clearCommentDraft(postId: number): void {
  const key = draftStorageKey(postId);
  if (!key) {
    return;
  }

  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // Ignore storage errors.
  }
}
