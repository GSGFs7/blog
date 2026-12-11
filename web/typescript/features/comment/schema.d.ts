export interface CommentListItem {
  id: number;
  content: string;
  post_id: number;
  guest_id: string;
  guest_name: string;
  created_at: string;
  updated_at: string;
  avatar: string;
}

export interface CommentListResponse {
  comments: CommentListItem[];
}
