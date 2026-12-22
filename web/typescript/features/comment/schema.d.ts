export interface CommentListItem {
  id: number;
  content: string;
  post_id: number;
  author_key: string | null;
  guest_name: string;
  is_anonymous: boolean;
  created_at: string;
  updated_at: string;
  avatar: string;
}

export interface CommentListResponse {
  comments: CommentListItem[];
}
