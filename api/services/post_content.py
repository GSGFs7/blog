from jieba_rs_py import tokenize_document

from api.markdown import Markdown
from api.models import Post


def generate_post_fields(content: str, *, markdown_only: bool = False) -> dict:
    html, toc = Markdown().render_with_toc(content)
    fields = {"content_html": html, "toc": toc}
    if not markdown_only:
        fields["tokenized_content"] = tokenize_document(content)
    return fields


def regenerate_post_content(post_id: int, *, markdown_only: bool = False) -> bool:
    posts = Post.objects.filter(pk=post_id)
    content = posts.values_list("content", flat=True).first()
    if content is None:
        return False

    fields = generate_post_fields(content, markdown_only=markdown_only)
    return posts.filter(content=content).update(**fields) == 1
