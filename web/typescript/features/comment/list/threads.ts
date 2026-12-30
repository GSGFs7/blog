import type { CommentListItem, CommentReplyTarget } from "../types";

export interface CommentEntry {
  comment: CommentListItem;
  rootId: number;
  floorLabel: string;
  replyToFloorLabel: string | null;
  replies: CommentEntry[];
}

export interface CommentGroup {
  authorKey: string | null;
  guestName: string;
  avatar: string;
  entries: CommentEntry[];
}

export interface CommentThread {
  group: CommentGroup;
  rootId: number;
  replies: CommentEntry[];
}

export function formatCommentTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "";
  }

  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function isSameAuthor(group: CommentGroup, comment: CommentListItem): boolean {
  return (
    !comment.is_deleted &&
    !comment.is_anonymous &&
    comment.author_key !== null &&
    comment.author_key !== "" &&
    group.authorKey === comment.author_key &&
    group.guestName === comment.guest_name &&
    group.avatar === comment.avatar
  );
}

function displayGuestName(comment: CommentListItem): string {
  return comment.is_deleted ? "已删除" : comment.guest_name || "匿名用户";
}

export function groupConsecutiveEntries(entries: readonly CommentEntry[]): CommentGroup[] {
  const groups: CommentGroup[] = [];
  for (const entry of entries) {
    const last = groups[groups.length - 1];
    if (last && isSameAuthor(last, entry.comment)) {
      last.entries.push(entry);
    } else {
      groups.push({
        authorKey: entry.comment.author_key,
        guestName: displayGuestName(entry.comment),
        avatar: entry.comment.avatar,
        entries: [entry],
      });
    }
  }
  return groups;
}

export function buildThreads(items: readonly CommentListItem[]): CommentThread[] {
  const rootEntries: CommentEntry[] = [];
  const rootById = new Map<number, CommentEntry>();
  const floorById = new Map<number, string>();

  for (const comment of items) {
    if (comment.root_id != null) {
      continue;
    }
    const floorLabel = `#${rootEntries.length + 1}`;
    const entry: CommentEntry = {
      comment,
      rootId: comment.id,
      floorLabel,
      replyToFloorLabel: null,
      replies: [],
    };
    rootEntries.push(entry);
    rootById.set(comment.id, entry);
    floorById.set(comment.id, floorLabel);
  }

  for (const comment of items) {
    if (comment.root_id == null) {
      continue;
    }
    const rootEntry = rootById.get(comment.root_id);
    if (!rootEntry) {
      continue;
    }
    const floorLabel = `${rootEntry.floorLabel}.${rootEntry.replies.length + 1}`;
    const replyEntry: CommentEntry = {
      comment,
      rootId: rootEntry.rootId,
      floorLabel,
      replyToFloorLabel: null,
      replies: [],
    };
    rootEntry.replies.push(replyEntry);
    floorById.set(comment.id, floorLabel);
  }

  for (const rootEntry of rootEntries) {
    for (const reply of rootEntry.replies) {
      const targetId = reply.comment.reply_to_id;
      if (targetId != null && targetId !== rootEntry.rootId) {
        reply.replyToFloorLabel = floorById.get(targetId) ?? null;
      }
    }
  }

  const threads: CommentThread[] = [];
  for (const entry of rootEntries) {
    const last = threads[threads.length - 1];
    if (last && last.replies.length === 0 && isSameAuthor(last.group, entry.comment)) {
      last.group.entries.push(entry);
      if (entry.replies.length > 0) {
        last.rootId = entry.rootId;
        last.replies = entry.replies;
      }
    } else {
      threads.push({
        group: {
          authorKey: entry.comment.author_key,
          guestName: displayGuestName(entry.comment),
          avatar: entry.comment.avatar,
          entries: [entry],
        },
        rootId: entry.rootId,
        replies: entry.replies,
      });
    }
  }
  return threads;
}

function toReplyTarget(entry: CommentEntry): CommentReplyTarget {
  return {
    id: entry.comment.id,
    rootId: entry.rootId,
    floorLabel: entry.floorLabel,
    guestName: entry.comment.is_deleted ? "已删除评论" : entry.comment.guest_name,
  };
}

export function findReplyTargetInThreads(
  threads: readonly CommentThread[],
  id: number,
): CommentReplyTarget | null {
  for (const thread of threads) {
    for (const entry of thread.group.entries) {
      if (entry.comment.id === id) {
        return toReplyTarget(entry);
      }
    }
    for (const reply of thread.replies) {
      if (reply.comment.id === id) {
        return toReplyTarget(reply);
      }
    }
  }
  return null;
}
