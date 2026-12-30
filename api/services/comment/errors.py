from enum import StrEnum


class CommentErrorCode(StrEnum):
    NOT_AUTHENTICATED = "not_authenticated"
    COMMENTS_DISABLED = "comments_disabled"
    RATE_LIMITED = "rate_limited"
    POW_DISABLED = "pow_disabled"
    POST_NOT_FOUND = "post_not_found"
    REPLY_TARGET_NOT_FOUND = "reply_target_not_found"
    CAPTCHA_REQUIRED = "captcha_required"
    CAPTCHA_INVALID = "captcha_invalid"
    CAPTCHA_CONSUMED = "captcha_consumed"
    INVALID_CONTENT = "invalid_content"
    CONTENT_TOO_COMPLEX = "content_too_complex"
    CAPTCHA_UNAVAILABLE = "captcha_unavailable"
    RENDERER_UNAVAILABLE = "renderer_unavailable"


_DEFAULT_MESSAGES: dict[CommentErrorCode, str] = {
    CommentErrorCode.NOT_AUTHENTICATED: "Not authenticated",
    CommentErrorCode.COMMENTS_DISABLED: "Comments are disabled",
    CommentErrorCode.RATE_LIMITED: "Too many requests",
    CommentErrorCode.POW_DISABLED: "Proof of work is disabled",
    CommentErrorCode.POST_NOT_FOUND: "Post not found",
    CommentErrorCode.REPLY_TARGET_NOT_FOUND: "Reply target not found",
    CommentErrorCode.INVALID_CONTENT: "Invalid comment content",
    CommentErrorCode.CONTENT_TOO_COMPLEX: "Comment content is too complex",
    CommentErrorCode.CAPTCHA_UNAVAILABLE: "Captcha temporarily unavailable",
    CommentErrorCode.RENDERER_UNAVAILABLE: "Comment renderer temporarily unavailable",
}


class CommentError(Exception):
    def __init__(self, code: CommentErrorCode, message: str | None = None):
        super().__init__(_DEFAULT_MESSAGES[code] if message is None else message)
        self.code = code


class GuestNotFound(Exception):
    pass
