use markdown_it::MarkdownIt;
use markdown_it::document::{Node, NodeId};
use markdown_it::parser::block::{BlockRule, BlockState};
use markdown_it::render::{NodeRenderer, RenderContext, Writer, escape_html};

use super::parser::CommentTransparentRenderer;

const MAX_SPOILER_TITLE_CHARS: usize = 100;

pub(super) fn add(md: &mut MarkdownIt) {
    crate::spoiler::inline_plugin().install(md);

    md.block.add_rule::<SpoilerContainerScanner>();
    md.add_renderer::<CommentSpoilerContainer, _>("html", CommentSpoilerHtmlRenderer);
    md.add_renderer::<CommentSpoilerContainer, _>("text", CommentTransparentRenderer);
}

#[derive(Debug)]
pub(super) struct CommentSpoilerContainer {
    pub(super) title: Option<String>,
}

struct CommentSpoilerHtmlRenderer;

impl NodeRenderer<CommentSpoilerContainer> for CommentSpoilerHtmlRenderer {
    fn render(
        &self,
        node: &Node,
        value: &CommentSpoilerContainer,
        context: &mut RenderContext<'_>,
        output: &mut Writer,
    ) {
        let title = value
            .title
            .as_deref()
            .map(str::trim)
            .filter(|t| !t.is_empty())
            .unwrap_or("spoiler");

        context.cr(output);
        output.write_str("<details class=\"spoiler\"><summary>");
        output.write_str(&escape_html(title));
        output.write_str("</summary>");
        context.cr(output);
        context.render_children(node.id(), output);
        output.write_str("</details>");
        context.cr(output);
    }
}

struct SpoilerContainerScanner;

impl SpoilerContainerScanner {
    fn scan_line(line: &str) -> Option<(usize, Option<String>)> {
        let line = line.trim_end();
        let marker_len = line.bytes().take_while(|b| *b == b':').count();
        if marker_len < 3 {
            return None;
        }

        let rest = line[marker_len..].trim_start();
        let after_name = rest.strip_prefix("spoiler")?;
        if let Some(next_ch) = after_name.chars().next()
            && (next_ch.is_ascii_alphanumeric() || next_ch == '-' || next_ch == '_')
        {
            return None;
        }

        let attrs_src = after_name.trim_start();
        let (title, attrs_len) = parse_spoiler_title_attrs(attrs_src)?;
        if !attrs_src[attrs_len..].trim().is_empty() {
            return None;
        }

        Some((marker_len, title))
    }

    fn scan(state: &mut BlockState<'_>) -> Option<(usize, Option<String>)> {
        let line = state.line();
        if state.line_indent(line) >= state.markdown_it().max_indent {
            return None;
        }
        Self::scan_line(state.get_line(line))
    }

    fn is_close(line: &str, marker_len: usize) -> bool {
        let line = line.trim_end();
        let len = line.bytes().take_while(|b| *b == b':').count();
        len >= marker_len && line[len..].trim().is_empty()
    }

    fn scan_end<'a>(
        start_line: usize,
        line_max: usize,
        marker_len: usize,
        max_indent: i32,
        get_line: impl Fn(usize) -> (&'a str, i32, bool),
    ) -> (usize, bool) {
        let mut marker_stack = vec![marker_len];
        let mut fence = None;
        for next_line in start_line + 1..line_max {
            let (line, indent, empty) = get_line(next_line);
            if !empty && indent < 0 {
                return (next_line, false);
            }
            if indent >= max_indent {
                continue;
            }
            if let Some((marker, width)) = fence {
                let tail = line.trim_start_matches(marker);
                if line.len() - tail.len() >= width && tail.trim_matches([' ', '\t']).is_empty() {
                    fence = None;
                }
                continue;
            }
            if let Some(marker @ ('`' | '~')) = line.chars().next() {
                let info = line.trim_start_matches(marker);
                let width = line.len() - info.len();
                if width >= 3 && (marker != '`' || !info.contains('`')) {
                    fence = Some((marker, width));
                    continue;
                }
            }
            if Self::is_close(line, *marker_stack.last().unwrap()) {
                marker_stack.pop();
                if marker_stack.is_empty() {
                    return (next_line, true);
                }
            } else if let Some((nested_marker_len, _)) = Self::scan_line(line) {
                marker_stack.push(nested_marker_len);
            }
        }
        (line_max, false)
    }
}

impl BlockRule for SpoilerContainerScanner {
    const MARKERS: &'static [char] = &[':'];
    const NAMES: &'static [&'static str] = &["comment_spoiler"];

    fn check(state: &mut BlockState<'_>) -> Option<()> {
        Self::scan(state).map(|_| ())
    }

    fn run(state: &mut BlockState<'_>) -> Option<(Option<NodeId>, usize)> {
        let (marker_len, title) = Self::scan(state)?;
        let start_line = state.line();
        let (next_line, have_end_marker) = Self::scan_end(
            start_line,
            state.line_max(),
            marker_len,
            state.markdown_it().max_indent,
            |line| {
                (
                    state.get_line(line),
                    state.line_indent(line),
                    state.is_empty(line),
                )
            },
        );

        let node = state
            .document
            .create_node(CommentSpoilerContainer { title });
        let _ = state.tokenize_nested_range(node, start_line + 1..next_line);
        Some((
            Some(node),
            next_line - start_line + usize::from(have_end_marker),
        ))
    }
}

fn parse_spoiler_title_attrs(src: &str) -> Option<(Option<String>, usize)> {
    if !src.starts_with('{') {
        return Some((None, 0));
    }

    let mut title = None;
    let mut chars = src.char_indices().skip(1);
    let mut end_pos = None;

    while let Some((idx, ch)) = chars.next() {
        if ch == '}' {
            end_pos = Some(idx + 1);
            break;
        }
        if ch.is_whitespace() {
            continue;
        }
        if ch == '#' || ch == '.' {
            while let Some((_, c)) = chars.clone().next() {
                if c.is_whitespace() || c == '}' || c == '.' || c == '#' {
                    break;
                }
                chars.next();
            }
            continue;
        }

        let mut key = String::new();
        key.push(ch);
        let mut has_equals = false;
        while let Some((_, c)) = chars.clone().next() {
            if c == '=' {
                has_equals = true;
                chars.next();
                break;
            }
            if c.is_whitespace() || c == '}' {
                break;
            }
            key.push(c);
            chars.next();
        }

        let mut value = String::new();
        if has_equals && let Some((_, c)) = chars.next() {
            if c == '"' || c == '\'' {
                let quote = c;
                while let Some((_, c)) = chars.next() {
                    if c == quote {
                        break;
                    }
                    if c == '\\' {
                        if let Some((_, next_c)) = chars.next() {
                            value.push(next_c);
                        }
                    } else {
                        value.push(c);
                    }
                }
            } else {
                value.push(c);
                while let Some((_, c)) = chars.clone().next() {
                    if c.is_whitespace() || c == '}' {
                        break;
                    }
                    value.push(c);
                    chars.next();
                }
            }
        }

        if key == "title" {
            let trimmed: String = value.trim().chars().take(MAX_SPOILER_TITLE_CHARS).collect();
            if !trimmed.is_empty() {
                title = Some(trimmed);
            }
        }
    }

    end_pos.map(|pos| (title, pos))
}
