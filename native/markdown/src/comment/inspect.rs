use std::collections::HashSet;

use markdown_it::document::edit::EditBatch;
use markdown_it::document::{Document, Node, StructuralEvent, Text, TextSpecial};
use markdown_it::plugins::cmark::block::blockquote::Blockquote;
use markdown_it::plugins::cmark::block::list::ListItem;
use markdown_it::plugins::cmark::block::paragraph::Paragraph;
use markdown_it::plugins::cmark::inline::backticks::CodeInline;
use markdown_it::plugins::cmark::inline::image::Image;
use markdown_it::plugins::cmark::inline::newline::{Hardbreak, Softbreak};
use url::Origin;

use super::spoiler::CommentSpoilerContainer;
use super::{PyCommentImage, PyCommentLink, code, images, links};

// --- Single-pass AST inspection and link normalization ---

pub(super) struct ExtractedComment {
    pub(super) plain_text: String,
    pub(super) prose_text: String,
    pub(super) code_text: String,
    pub(super) links: Vec<PyCommentLink>,
    pub(super) images: Vec<PyCommentImage>,
}

pub(super) fn normalize(
    document: &mut Document,
    site_origins: &HashSet<Origin>,
) -> ExtractedComment {
    let mut edits = EditBatch::new();
    let mut plain_text = String::new();
    let mut prose_text = String::new();
    let mut code_text = String::new();
    let mut links = Vec::new();
    let mut images = Vec::new();
    let mut image_depth = 0usize;
    let mut code_depth = 0usize;

    for event in document.events(document.root()) {
        let node = event.node();

        if matches!(event, StructuralEvent::Exit(_)) {
            if node.is::<Image>() {
                image_depth = image_depth.saturating_sub(1);
            } else if node.is::<CodeInline>() {
                code_depth = code_depth.saturating_sub(1);
            }
            continue;
        }

        if let Some(image) = node.cast::<Image>() {
            if image_depth == 0 {
                images.push(PyCommentImage {
                    node: node.id(),
                    url: image.url.clone(),
                    alt: images::collect_alt_text(document, node.id()),
                });
            }
            if matches!(event, StructuralEvent::Enter(_)) {
                image_depth += 1;
            }
            continue;
        }

        if let Some(url) = links::extract_link_url(node) {
            if image_depth == 0
                && let Some(link) = links::validate(url, site_origins)
            {
                edits.replace_value(node.id(), link.clone());
                links.push(link);
            } else {
                edits.replace_value(node.id(), links::CommentStrippedLink);
            }
            continue;
        }

        if node.is::<CodeInline>() {
            if matches!(event, StructuralEvent::Enter(_)) {
                code_depth += 1;
                if !code_text.is_empty() && !code_text.ends_with('\n') {
                    code_text.push('\n');
                }
            }
            continue;
        }

        if let Some(source) = code::source(node) {
            push_code_block(source, &mut plain_text, &mut code_text);
            continue;
        }

        if is_comment_block(node) {
            push_newline(&mut plain_text);
            push_newline(&mut prose_text);
        }

        if let Some(spoiler) = node.cast::<CommentSpoilerContainer>()
            && let Some(title) = spoiler.title.as_deref()
        {
            plain_text.push_str(title);
            push_newline(&mut plain_text);
            prose_text.push_str(title);
            push_newline(&mut prose_text);
            continue;
        }

        let section = if code_depth > 0 {
            &mut code_text
        } else {
            &mut prose_text
        };
        let text = node
            .cast::<Text>()
            .map(|v| v.as_str())
            .or_else(|| node.cast::<TextSpecial>().map(|v| v.content()));
        if let Some(text) = text {
            plain_text.push_str(text);
            section.push_str(text);
        } else if node.is::<Softbreak>() || node.is::<Hardbreak>() {
            push_newline(&mut plain_text);
            push_newline(section);
        }
    }

    edits.commit(document);

    ExtractedComment {
        plain_text: normalize_lines(&plain_text),
        prose_text: normalize_lines(&prose_text),
        code_text: code_text.trim().to_owned(),
        links,
        images,
    }
}

fn is_comment_block(node: &Node) -> bool {
    node.is::<Paragraph>()
        || node.is::<ListItem>()
        || node.is::<Blockquote>()
        || node.is::<CommentSpoilerContainer>()
}

fn push_code_block(content: &str, plain_text: &mut String, code_text: &mut String) {
    let trimmed = content.trim_end_matches('\n');
    if trimmed.is_empty() {
        return;
    }
    push_newline(plain_text);
    plain_text.push_str(trimmed);
    push_newline(plain_text);

    push_newline(code_text);
    code_text.push_str(trimmed);
    push_newline(code_text);
}

fn push_newline(output: &mut String) {
    if !output.is_empty() && !output.ends_with('\n') {
        output.push('\n');
    }
}

fn normalize_lines(raw: &str) -> String {
    raw.lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .collect::<Vec<_>>()
        .join("\n")
}
