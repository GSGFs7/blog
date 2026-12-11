from urllib.parse import urlencode

from django.core.paginator import AsyncPaginator
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect
from django.http.response import Http404
from django.shortcuts import aget_object_or_404, redirect, render
from django.template.response import TemplateResponse
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_safe

from api.models import Post
from web.cache import (
    private_page_response,
    public_page_response,
)


# Create your views here.
@require_safe
def index(request: HttpRequest) -> HttpResponse:
    return public_page_response(
        render(request, "web/pages/index.html"),
        edge_max_age=300,
        max_stale=86400,
    )


@require_GET
def test(request: HttpRequest) -> HttpResponse:
    return private_page_response(render(request, "web/pages/test.html"))


async def _get_blog_page_context(request: HttpRequest) -> dict:
    # page
    page = request.GET.get("page", "1")
    page = max(1, int(page)) if page.isdigit() else 1

    # get paginated obj
    all_posts = (
        Post.objects.filter(status="published")
        .select_related("category")
        .prefetch_related("tags")
    )
    paginator = AsyncPaginator(all_posts, 10)
    page_obj = await paginator.aget_page(page)

    # generate context
    page_number = page_obj.number
    post_list = await page_obj.aget_object_list()
    has_previous = await page_obj.ahas_previous()
    has_next = await page_obj.ahas_next()
    previous_page_number = (
        await page_obj.aprevious_page_number() if has_previous else None
    )
    next_page_number = await page_obj.anext_page_number() if has_next else None
    context = {
        "page_number": page_number,
        "post_list": post_list,
        "has_previous": has_previous,
        "has_next": has_next,
        "previous_page_number": previous_page_number,
        "next_page_number": next_page_number,
        "total_pages": await paginator.anum_pages(),
        "total_posts": await paginator.acount(),
    }
    return context


@require_safe
async def blog(request: HttpRequest) -> HttpResponse:
    context = await _get_blog_page_context(request)

    response = TemplateResponse(
        request,
        "web/pages/blog.html",
        context=context,
    )
    return public_page_response(
        response,
        edge_max_age=300,
        max_stale=86400,
    )


@require_safe
async def blog_markdown(request: HttpRequest) -> HttpResponse:
    context = await _get_blog_page_context(request)

    return TemplateResponse(
        request,
        "web/pages/blog.md",
        context=context,
        content_type="text/markdown; charset=utf-8",
    )


@require_GET
async def blog_random_post(request: HttpRequest) -> HttpResponse:
    # faster, but code more complex
    # ```py
    # published_posts = Post.objects.filter(status="published")
    # count = await published_posts.acount()
    # random_index = random.randint(0, count - 1)
    # post = await published_posts.only("slug")[
    #     random_index : random_index + 1
    # ].afirst()
    # ```

    # use Postgres random choice
    # poor performance when record exceed 10k (it will sacn every raw in the table)
    # I mean, it just a personal blog
    # even if you write it every day, it enough uses 27 years
    post = (
        await Post.objects.filter(status="published")
        .only("slug")
        .order_by("?")
        .afirst()
    )
    if post is None:
        return private_page_response(redirect("blog"))

    return private_page_response(redirect("blog_post_slug", post_slug=post.slug))


async def blog_latest(request: HttpRequest) -> HttpResponse:
    try:
        post = await Post.objects.filter(status="published").alatest()
    except Post.DoesNotExist:
        raise Http404

    response = redirect("blog_post_slug", post_slug=post.slug)
    return response


@require_GET
async def blog_post_id(request: HttpRequest, post_id: int) -> HttpResponse:
    post = await aget_object_or_404(Post, id=post_id)
    return private_page_response(
        redirect("blog_post_slug", post_slug=post.slug, permanent=True)
    )


@require_safe
async def blog_post_slug(request: HttpRequest, post_slug: str) -> HttpResponse:
    post = await aget_object_or_404(
        Post.objects.select_related("category").prefetch_related("tags"),
        slug=post_slug,
        status="published",
    )

    context = {
        "title": post.title,
        "content_html": post.content_html,
        "toc": post.toc,
        "layout": post.layout,
        "slug": post.slug,
        "meta_description": post.meta_description,
        "keywords": post.keywords,
        "og_image": post.header_image or post.cover_image or "",
        "published_at": post.published_at,
        "content_update_at": post.content_update_at,
        "category_name": post.category.name if post.category_id else "",
        "tag_names": [t.name for t in post.tags.all()],
        "post_id": post.id,
    }
    response = TemplateResponse(
        request,
        "web/pages/blog_post.html",
        context=context,
    )
    return public_page_response(
        response,
        edge_max_age=300,
        max_stale=86400,
    )


@require_GET
async def blog_post_markdown(
    request: HttpRequest,
    post_slug: str,
) -> HttpResponse:
    post = await aget_object_or_404(
        Post.objects.only("slug", "content"),
        slug=post_slug,
        status="published",
    )
    response = HttpResponse(
        post.content,
        content_type="text/markdown; charset=utf-8",
    )
    response["Content-Disposition"] = f'inline; filename="{post.slug}.md"'
    return response


@require_safe
def about(request: HttpRequest) -> HttpResponse:
    response = render(request, "web/pages/about.html")
    return public_page_response(
        response,
        edge_max_age=300,
        max_stale=86400,
    )


@require_safe
def entertainment(request: HttpRequest) -> HttpResponse:
    response = render(request, "web/pages/entertainment.html")
    return public_page_response(
        response,
        edge_max_age=300,
        max_stale=86400,
    )


@require_safe
def privacy(request: HttpRequest) -> HttpResponse:
    response = render(request, "web/pages/privacy.html")
    return public_page_response(
        response,
        edge_max_age=300,
        max_stale=86400,
    )


@never_cache
@require_GET
def user(request: HttpRequest) -> HttpResponse:
    identity = request.oauth_identity
    if not identity:
        # needs login
        params = urlencode({"return_to": reverse("user")})
        return private_page_response(redirect(f"{reverse('login')}?{params}"))

    response = render(
        request,
        "web/pages/user.html",
        {
            "oauth_identity": identity,
            "guest": identity.guest,
        },
    )
    return private_page_response(response)


# nginx will process this in prod
@require_GET
def favicon(request: HttpRequest) -> HttpResponse:
    return HttpResponsePermanentRedirect(static("favicon.ico"))


@require_GET
def robots(request: HttpRequest) -> HttpResponse:
    return HttpResponsePermanentRedirect(static("robots.txt"))


@require_GET
def llms(request: HttpRequest) -> HttpResponse:
    recent_posts = (
        Post.objects.filter(status="published")
        .only("title", "slug", "meta_description")
        .order_by("-published_at", "-created_at", "-pk")[:5]
    )
    return render(
        request,
        "web/llms.txt",
        {"recent_posts": recent_posts},
        content_type="text/plain; charset=utf-8",
    )


# sync only
def page_not_found(
    request: HttpRequest,
    exception: Exception,
) -> HttpResponse:
    user = getattr(request, "user", None)
    visitor = (
        user.get_username() if user is not None and user.is_authenticated else "visitor"
    )
    context = {"visitor": visitor}
    return private_page_response(
        TemplateResponse(request, "404.html", context=context, status=404)
    )


def server_error(request: HttpRequest) -> HttpResponse:
    return private_page_response(render(request, "500.html", status=500))
