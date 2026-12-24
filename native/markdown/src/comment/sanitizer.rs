use std::borrow::Cow;
use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;

use ammonia::{Builder, UrlRelative, UrlRelativeEvaluate};

use super::links::{EXTERNAL_LINK_REL, is_safe_relative_href, parse_http_url};
use super::{code, images};

const MAX_SYNTECT_CLASS_SUFFIX_LEN: usize = 64;
const COMMENT_TAGS: &[&str] = &[
    "p",
    "br",
    "strong",
    "em",
    "del",
    "blockquote",
    "ul",
    "ol",
    "li",
    "pre",
    "code",
    "a",
    "span",
    "details",
    "summary",
];

static COMMENT_IMAGE_SANITIZER: LazyLock<Builder<'static>> = LazyLock::new(|| {
    let mut builder = build_comment_sanitizer();
    builder
        .add_tags(["img"])
        .add_tag_attributes("img", ["src", "alt", "width", "height"]);
    builder
});
static COMMENT_SANITIZER: LazyLock<Builder<'static>> = LazyLock::new(build_comment_sanitizer);

pub(super) fn clean(html: &str, has_images: bool) -> String {
    let sanitizer = if has_images {
        &COMMENT_IMAGE_SANITIZER
    } else {
        &COMMENT_SANITIZER
    };
    sanitizer.clean(html).to_string()
}

// --- Ammonia sanitizer ---

struct CommentRelativeUrlPolicy;

impl UrlRelativeEvaluate<'_> for CommentRelativeUrlPolicy {
    fn evaluate<'a>(&self, url: &'a str) -> Option<Cow<'a, str>> {
        if is_safe_relative_href(url) {
            Some(Cow::Borrowed(url.trim()))
        } else {
            None
        }
    }
}

fn build_comment_sanitizer() -> Builder<'static> {
    let mut builder = Builder::empty();
    builder
        .tags(COMMENT_TAGS.iter().copied().collect())
        .clean_content_tags(HashSet::from(["script", "style"]))
        .generic_attributes(HashSet::new())
        .tag_attributes(HashMap::from([
            ("a", HashSet::from(["href", "rel"])),
            ("ol", HashSet::from(["start"])),
            ("details", HashSet::from(["class"])),
            ("span", HashSet::from(["class"])),
            ("code", HashSet::from(["class"])),
        ]))
        .link_rel(None)
        .url_schemes(HashSet::from(["http", "https"]))
        .url_relative(UrlRelative::Custom(Box::new(CommentRelativeUrlPolicy)))
        .attribute_filter(filter_comment_attribute);
    builder
}

fn filter_comment_attribute<'a>(
    tag: &str,
    attribute: &str,
    value: &'a str,
) -> Option<Cow<'a, str>> {
    match (tag, attribute) {
        ("img", "src") => images::valid_src(value).then_some(Cow::Borrowed(value)),
        ("img", "alt") => Some(Cow::Borrowed(value)),
        ("img", "width" | "height") => value.parse::<u32>().ok().map(|_| Cow::Borrowed(value)),
        ("a", "href") => {
            let trimmed = value.trim();
            if trimmed.starts_with('/') {
                return is_safe_relative_href(trimmed).then_some(Cow::Borrowed(trimmed));
            }
            parse_http_url(trimmed).map(|_| Cow::Borrowed(trimmed))
        }
        ("a", "rel") => (value == EXTERNAL_LINK_REL).then_some(Cow::Borrowed(EXTERNAL_LINK_REL)),
        ("ol", "start") => {
            (!value.is_empty() && value.len() <= 10 && value.bytes().all(|b| b.is_ascii_digit()))
                .then_some(Cow::Borrowed(value))
        }
        ("details", "class") => filter_class_list(value, |token| token == "spoiler"),
        ("span", "class") => filter_class_list(value, |token| {
            token == "heimu" || is_valid_syntect_class(token)
        }),
        ("code", "class") => filter_class_list(value, |token| {
            token == "syntect-code"
                || token
                    .strip_prefix("language-")
                    .is_some_and(code::valid_language_token)
        }),
        _ => None,
    }
}

fn filter_class_list<'a>(value: &'a str, predicate: impl Fn(&str) -> bool) -> Option<Cow<'a, str>> {
    let tokens: Vec<&str> = value.split_whitespace().filter(|t| predicate(t)).collect();
    if tokens.is_empty() {
        None
    } else if tokens.len() == 1 && tokens[0] == value {
        Some(Cow::Borrowed(value))
    } else {
        Some(Cow::Owned(tokens.join(" ")))
    }
}

fn is_valid_syntect_class(token: &str) -> bool {
    let Some(suffix) = token.strip_prefix("syntect-") else {
        return false;
    };
    !suffix.is_empty()
        && suffix.len() <= MAX_SYNTECT_CLASS_SUFFIX_LEN
        && suffix
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
}
