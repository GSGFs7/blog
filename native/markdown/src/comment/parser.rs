use markdown_it::MarkdownIt;
use markdown_it::document::Node;
use markdown_it::plugins::extra::strikethrough::Strikethrough;
use markdown_it::render::{NodeRenderer, RenderContext, Writer};

use super::{MAX_COMMENT_NESTING, code, images, links, spoiler};

pub(super) fn build() -> MarkdownIt {
    let mut md = MarkdownIt::empty();
    md.max_nesting = MAX_COMMENT_NESTING;
    md.render_options.breaks = true;

    markdown_it::plugins::cmark::inline::newline::add(&mut md);
    markdown_it::plugins::cmark::inline::escape::add(&mut md);
    markdown_it::plugins::cmark::inline::backticks::add(&mut md);
    markdown_it::plugins::cmark::inline::emphasis::add(&mut md);
    markdown_it::plugins::cmark::inline::link::add(&mut md);
    markdown_it::plugins::cmark::inline::image::add(&mut md);
    markdown_it::plugins::cmark::inline::autolink::add(&mut md);
    markdown_it::plugins::cmark::inline::entity::add(&mut md);

    markdown_it::plugins::cmark::block::fence::add(&mut md);
    markdown_it::plugins::cmark::block::blockquote::add(&mut md);
    markdown_it::plugins::cmark::block::list::add(&mut md);
    markdown_it::plugins::cmark::block::reference::add(&mut md);
    markdown_it::plugins::cmark::block::paragraph::add(&mut md);

    markdown_it::plugins::extra::strikethrough::add(&mut md);
    md.add_renderer::<Strikethrough, _>("html", CommentDelHtmlRenderer);
    markdown_it::plugins::extra::linkify::add(&mut md);

    spoiler::add(&mut md);
    images::add(&mut md);
    links::add(&mut md);
    code::add(&mut md);
    md
}

// --- Custom AST nodes & renderers ---

struct CommentDelHtmlRenderer;

impl NodeRenderer<Strikethrough> for CommentDelHtmlRenderer {
    fn render(
        &self,
        node: &Node,
        _: &Strikethrough,
        context: &mut RenderContext<'_>,
        output: &mut Writer,
    ) {
        output.write_str("<del>");
        context.render_children(node.id(), output);
        output.write_str("</del>");
    }
}

pub(super) struct CommentTransparentRenderer;

impl<T: markdown_it::document::NodeValue> NodeRenderer<T> for CommentTransparentRenderer {
    fn render(&self, node: &Node, _: &T, context: &mut RenderContext<'_>, output: &mut Writer) {
        context.render_children(node.id(), output);
    }
}
