use markdown_it::MarkdownIt;
use markdown_it::document::{Document, Node, NodeId, StructuralEvent, Text, TextSpecial};
use markdown_it::plugins::cmark::inline::image::Image;
use markdown_it::plugins::cmark::inline::newline::{Hardbreak, Softbreak};
use markdown_it::render::{NodeRenderer, RenderContext, Writer, escape_html};
use url::Url;

use super::links::{has_forbidden_href_chars, is_safe_relative_href};
use crate::types::ImageMetadata;

pub(super) fn add(md: &mut MarkdownIt) {
    md.add_renderer::<Image, _>("html", CommentImageHtmlRenderer);
}

pub(super) fn valid_src(src: &str) -> bool {
    if src.starts_with('/') {
        return is_safe_relative_href(src);
    }
    src.starts_with("https://")
        && !has_forbidden_href_chars(src)
        && Url::parse(src).is_ok_and(|url| {
            url.host().is_some() && url.username().is_empty() && url.password().is_none()
        })
}

struct CommentImageHtmlRenderer;

impl NodeRenderer<Image> for CommentImageHtmlRenderer {
    fn render(&self, node: &Node, _: &Image, context: &mut RenderContext<'_>, output: &mut Writer) {
        let alt = collect_alt_text(context.document(), node.id());
        let Some(image) = node.ext().get::<ImageMetadata>() else {
            output.write_str(&escape_html(&alt));
            return;
        };
        output.write_str("<img src=\"");
        output.write_str(&escape_html(&image.src));
        output.write_str("\" alt=\"");
        output.write_str(&escape_html(&alt));
        output.write_str("\"");
        for (name, size) in [("width", image.width), ("height", image.height)] {
            if let Some(size) = size {
                output.write_str(&format!(" {name}=\"{size}\""));
            }
        }
        output.write_str(">");
    }
}

pub(super) fn collect_alt_text(document: &Document, root: NodeId) -> String {
    let mut alt = String::new();
    for event in document.events(root) {
        let node = match event {
            StructuralEvent::Enter(node) | StructuralEvent::Leaf(node) => node,
            StructuralEvent::Exit(_) => continue,
        };
        if let Some(value) = node.cast::<Text>() {
            alt.push_str(value.as_str());
        } else if let Some(value) = node.cast::<TextSpecial>() {
            alt.push_str(value.content());
        } else if node.is::<Softbreak>() || node.is::<Hardbreak>() {
            alt.push(' ');
        }
    }
    alt
}
