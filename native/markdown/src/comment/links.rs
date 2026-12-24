use std::collections::HashSet;

use markdown_it::MarkdownIt;
use markdown_it::document::Node;
use markdown_it::plugins::cmark::inline::autolink::Autolink;
use markdown_it::plugins::cmark::inline::link::Link;
use markdown_it::plugins::extra::linkify::Linkified;
use markdown_it::render::{NodeRenderer, RenderContext, Writer, escape_html};
use url::{Origin, Url};

use super::PyCommentLink;
use super::parser::CommentTransparentRenderer;

pub(super) const EXTERNAL_LINK_REL: &str = "nofollow ugc noopener noreferrer";
const DUMMY_SITE_BASE: &str = "https://comment-site.invalid";

pub(super) fn add(md: &mut MarkdownIt) {
    md.add_renderer::<PyCommentLink, _>("html", CommentAnchorHtmlRenderer);
    md.add_renderer::<PyCommentLink, _>("text", CommentTransparentRenderer);
    md.add_renderer::<CommentStrippedLink, _>("html", CommentTransparentRenderer);
    md.add_renderer::<CommentStrippedLink, _>("text", CommentTransparentRenderer);
}

struct CommentAnchorHtmlRenderer;

impl NodeRenderer<PyCommentLink> for CommentAnchorHtmlRenderer {
    fn render(
        &self,
        node: &Node,
        anchor: &PyCommentLink,
        context: &mut RenderContext<'_>,
        output: &mut Writer,
    ) {
        output.write_str("<a href=\"");
        output.write_str(&escape_html(&anchor.url));
        if anchor.is_external {
            output.write_str("\" rel=\"");
            output.write_str(EXTERNAL_LINK_REL);
        }
        output.write_str("\">");
        context.render_children(node.id(), output);
        output.write_str("</a>");
    }
}

#[derive(Debug)]
pub(super) struct CommentStrippedLink;

// --- URL validation & origin checks ---

pub(super) fn parse_site_origins(site_origins: &[String]) -> HashSet<Origin> {
    let mut origins = HashSet::new();
    for raw in site_origins {
        let trimmed = raw.trim();
        if trimmed.is_empty() || trimmed.contains('*') {
            continue;
        }
        let Ok(url) = Url::parse(trimmed) else {
            continue;
        };
        if matches!(url.scheme(), "http" | "https")
            && url.host().is_some()
            && url.username().is_empty()
            && url.password().is_none()
        {
            origins.insert(url.origin());
        }
    }
    origins
}

pub(super) fn has_forbidden_href_chars(value: &str) -> bool {
    value.bytes().any(|b| b < 0x20 || b == 0x7f || b == b'\\')
}

pub(super) fn is_safe_relative_href(raw: &str) -> bool {
    let trimmed = raw.trim();
    if !trimmed.starts_with('/') || trimmed.starts_with("//") || has_forbidden_href_chars(trimmed) {
        return false;
    }
    let after_slash = &trimmed[1..];
    if after_slash.len() >= 3
        && (after_slash.as_bytes()[..3].eq_ignore_ascii_case(b"%5c")
            || after_slash.as_bytes()[..3].eq_ignore_ascii_case(b"%2f"))
    {
        return false;
    }
    let Ok(base) = Url::parse(DUMMY_SITE_BASE) else {
        return false;
    };
    let Ok(joined) = base.join(trimmed) else {
        return false;
    };
    joined.scheme() == "https"
        && joined.host_str() == Some("comment-site.invalid")
        && joined.username().is_empty()
        && joined.password().is_none()
}

fn has_explicit_http_scheme(value: &str) -> bool {
    let bytes = value.as_bytes();
    (bytes.len() >= 7 && bytes[..7].eq_ignore_ascii_case(b"http://"))
        || (bytes.len() >= 8 && bytes[..8].eq_ignore_ascii_case(b"https://"))
}

pub(super) fn parse_http_url(value: &str) -> Option<Url> {
    if !has_explicit_http_scheme(value) || has_forbidden_href_chars(value) {
        return None;
    }
    let url = Url::parse(value).ok()?;
    (matches!(url.scheme(), "http" | "https") && url.host().is_some()).then_some(url)
}

pub(super) fn validate(raw: &str, site_origins: &HashSet<Origin>) -> Option<PyCommentLink> {
    let trimmed = raw.trim();
    if trimmed.starts_with('/') {
        return is_safe_relative_href(trimmed).then(|| PyCommentLink {
            url: trimmed.to_owned(),
            is_external: false,
        });
    }
    let url = parse_http_url(trimmed)?;
    let is_internal = url.username().is_empty()
        && url.password().is_none()
        && site_origins.contains(&url.origin());
    Some(PyCommentLink {
        url: url.into(),
        is_external: !is_internal,
    })
}

pub(super) fn extract_link_url(node: &Node) -> Option<&str> {
    if let Some(link) = node.cast::<Link>() {
        Some(&link.url)
    } else if let Some(link) = node.cast::<Autolink>() {
        Some(&link.url)
    } else if let Some(link) = node.cast::<Linkified>() {
        Some(&link.url)
    } else {
        None
    }
}
