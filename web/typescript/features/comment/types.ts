export interface CommentListItem {
  id: number;
  content: string;
  post_id: number;
  root_id?: number | null;
  reply_to_id?: number | null;
  reply_to_name?: string | null;
  author_key: string | null;
  guest_name: string;
  is_anonymous: boolean;
  is_deleted?: boolean;
  created_at: string;
  updated_at: string;
  avatar: string;
}

export interface CommentListResponse {
  comments: CommentListItem[];
}

export interface CommentReplyTarget {
  id: number;
  rootId: number;
  floorLabel: string;
  guestName: string;
}
