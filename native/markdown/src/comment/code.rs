use markdown_it::MarkdownIt;
use markdown_it::common::utils::unescape_all;
use markdown_it::document::edit::EditBatch;
use markdown_it::document::{Node, NodeId};
use markdown_it::parser::core::{CoreRule, CoreState};
use markdown_it::plugins::cmark::block::fence::CodeFence;
use markdown_it::plugins::extra::syntect::SyntectSnippet;
use markdown_it::render::{NodeRenderer, RenderContext, Writer, escape_html};

pub(super) const MAX_HIGHLIGHT_BLOCKS: usize = 8;
const MAX_HIGHLIGHT_BLOCK_BYTES: usize = 2_048;
const MAX_HIGHLIGHT_TOTAL_BYTES: usize = 4_096;
const MAX_HIGHLIGHT_LINES_PER_BLOCK: usize = 100;
const MAX_HIGHLIGHT_LINE_BYTES: usize = 512;
const MAX_LANG_TOKEN_LEN: usize = 32;

pub(super) fn add(md: &mut MarkdownIt) {
    md.add_renderer::<PlainCodeBlock, _>("html", PlainCodeBlockHtmlRenderer);
    md.add_renderer::<PlainCodeBlock, _>("text", PlainCodeBlockTextRenderer);

    md.add_rule_instance(CommentCodeBudgetRule)
        .after_named("inline")
        .before_named("syntect");
    markdown_it::plugins::extra::syntect::add(md);
    markdown_it::plugins::extra::syntect::set_to_classed(md);
}

pub(super) fn source(node: &Node) -> Option<&str> {
    if let Some(block) = node.cast::<PlainCodeBlock>() {
        return Some(&block.content);
    }
    if node.is::<SyntectSnippet>() {
        return node
            .ext()
            .get::<CodeSourceText>()
            .map(|source| source.0.as_str());
    }
    None
}

#[derive(Debug)]
struct PlainCodeBlock {
    content: String,
    language: Option<String>,
}

struct PlainCodeBlockHtmlRenderer;

impl NodeRenderer<PlainCodeBlock> for PlainCodeBlockHtmlRenderer {
    fn render(
        &self,
        _: &Node,
        block: &PlainCodeBlock,
        context: &mut RenderContext<'_>,
        output: &mut Writer,
    ) {
        output.write_str("<pre>");
        if let Some(language) = &block.language {
            output.write_str("<code class=\"language-");
            output.write_str(&escape_html(language));
            output.write_str("\">");
        } else {
            output.write_str("<code>");
        }
        output.write_str(&escape_html(&block.content));
        output.write_str("</code></pre>");
        context.cr(output);
    }
}

struct PlainCodeBlockTextRenderer;

impl NodeRenderer<PlainCodeBlock> for PlainCodeBlockTextRenderer {
    fn render(
        &self,
        _: &Node,
        block: &PlainCodeBlock,
        context: &mut RenderContext<'_>,
        output: &mut Writer,
    ) {
        context.cr(output);
        output.write_str(&block.content);
        context.cr(output);
    }
}

#[derive(Debug, Clone)]
struct CodeSourceText(String);

struct CommentCodeBudgetRule;

impl CoreRule for CommentCodeBudgetRule {
    const NAMES: &'static [&'static str] = &["comment_code_budget"];

    fn run(&self, state: &mut CoreState<'_>) {
        let document = &mut *state.document;
        let mut edits = EditBatch::new();
        let mut highlighted_blocks = 0usize;
        let mut highlighted_bytes = 0usize;
        let mut preserved_sources: Vec<(NodeId, String)> = Vec::new();

        for node in document.subtree(document.root()) {
            let Some(fence) = node.cast::<CodeFence>() else {
                continue;
            };
            let content = fence.as_str().to_owned();
            let language = sanitize_language_token(&fence.info);

            let within_budget = language.is_some()
                && highlighted_blocks < MAX_HIGHLIGHT_BLOCKS
                && content.len() <= MAX_HIGHLIGHT_BLOCK_BYTES
                && highlighted_bytes.saturating_add(content.len()) <= MAX_HIGHLIGHT_TOTAL_BYTES
                && code_lines_within_budget(&content);

            if within_budget {
                let lang = language.expect("checked above");
                highlighted_blocks += 1;
                highlighted_bytes += content.len();
                preserved_sources.push((node.id(), content.clone()));
                edits.replace_value(
                    node.id(),
                    CodeFence::new(lang, fence.marker, fence.marker_len, content),
                );
            } else {
                edits.replace_value(node.id(), PlainCodeBlock { content, language });
            }
        }

        edits.commit(document);
        for (node_id, content) in preserved_sources {
            document
                .node_mut(node_id)
                .ext_mut()
                .insert(CodeSourceText(content));
        }
    }
}

fn code_lines_within_budget(content: &str) -> bool {
    let mut line_count = 0usize;
    for line in content.split('\n') {
        line_count += 1;
        if line_count > MAX_HIGHLIGHT_LINES_PER_BLOCK || line.len() > MAX_HIGHLIGHT_LINE_BYTES {
            return false;
        }
    }
    true
}

fn sanitize_language_token(info: &str) -> Option<String> {
    let unescaped = unescape_all(info);
    let trimmed = unescaped.trim();
    let first = trimmed.split_whitespace().next().unwrap_or("");
    let token = first.split('{').next().unwrap_or("");
    valid_language_token(token).then(|| token.to_owned())
}

pub(super) fn valid_language_token(lang: &str) -> bool {
    !lang.is_empty()
        && lang.len() <= MAX_LANG_TOKEN_LEN
        && lang
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'+' | b'#' | b'.'))
}
