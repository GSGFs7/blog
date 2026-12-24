use super::code::MAX_HIGHLIGHT_BLOCKS;
use super::*;

fn render_comment(
    src: &str,
    origins: &[String],
) -> Result<(PyCommentRenderPlan, String), MarkdownError> {
    let mut plan = prepare_comment(src, origins)?;
    let html = finish_comment(
        plan.document.take().unwrap(),
        Vec::new(),
        MAX_COMMENT_HTML_BYTES,
    )?;
    Ok((plan, html))
}

fn origins(values: &[&str]) -> Vec<String> {
    values.iter().map(|s| (*s).to_owned()).collect()
}

#[test]
fn requires_visible_text_without_stripping_format_characters() {
    for src in [
        "\u{200b}",
        " \u{200c}\u{200d}\n\u{2060}\u{feff}",
        "**\u{fe0f}**",
        "&#8203;",
        "`\u{200b}`",
    ] {
        assert!(!prepare_comment(src, &[]).unwrap().has_content(), "{src:?}");
    }

    for src in ["👩\u{200d}💻", "中\u{200b}文", "❤\u{fe0f}"] {
        let (plan, html) = render_comment(src, &[]).unwrap();
        assert!(plan.has_content());
        assert_eq!(plan.plain_text, src);
        assert_eq!(html, format!("<p>{src}</p>\n"));
    }
}

#[test]
fn renders_supported_comment_syntax() {
    let src = "第一行\n第二行\n\n**加粗** *斜体* ~~删除~~ `code` ||剧透||\n\n> 引用\n\n- 列表一\n- 列表二\n\n3. 有序一\n4. 有序二\n\n```rust\nfn main() {}\n```\n\n:::spoiler{title=\"折叠标题\"}\n内部 **文本**\n:::";
    let (result, html) = render_comment(src, &[]).unwrap();

    for expected in [
        "<p>第一行<br>\n第二行</p>",
        "<strong>加粗</strong>",
        "<em>斜体</em>",
        "<del>删除</del>",
        "<code>code</code>",
        "<span class=\"heimu\">剧透</span>",
        "<blockquote>",
        "<ul>",
        "<li>列表一</li>",
        "<ol start=\"3\">",
        "<pre><code class=\"syntect-code language-rust\">",
        "<span class=\"syntect-line\">",
        "<details class=\"spoiler\"><summary>折叠标题</summary>",
        "<strong>文本</strong>",
    ] {
        assert!(html.contains(expected), "missing {expected} in:\n{}", html);
    }
    assert_eq!(result.images.len(), 0);
    assert!(result.links.is_empty());
    assert!(result.code_text.contains("code"));
    assert!(result.code_text.contains("fn main() {}"));
    assert!(!result.prose_text.contains("fn main()"));
    assert!(result.plain_text.contains("fn main() {}"));
    assert!(result.prose_text.contains("折叠标题"));
}

#[test]
fn disables_raw_html_headings_tables_math_footnotes_hr_and_other_directives() {
    let src = "---\ntitle: fm\n---\n\n# 标题\n\n二级\n---\n\n<script>alert(1)</script><img src=x onerror=alert(2)>\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n$x^2$\n\n脚注[^1]\n\n[^1]: 说明\n\n:::music{src=\"a.mp3\"}\n:::\n\n:::terminal\nrun\n:::\n\n:note[文字]{text=\"注解\"}";
    let (_, html) = render_comment(src, &[]).unwrap();

    for forbidden in [
        "<h1",
        "<h2",
        "<hr",
        "<script",
        "<img",
        "<table",
        "<math",
        "katex",
        "footnote",
        "class=\"directive",
        "data-solid-island",
        "data-note",
        "class=\"terminal",
    ] {
        assert!(
            !html.contains(forbidden),
            "forbidden {forbidden} in:\n{}",
            html
        );
    }
    assert!(html.contains("&lt;script&gt;alert(1)&lt;/script&gt;"));
    assert!(html.contains("&lt;img src=x onerror=alert(2)&gt;"));
    assert!(html.contains("# 标题"));
    assert!(html.contains(":::terminal"));
}

#[test]
fn replaces_images_with_alt_text_and_counts_them() {
    let src = "看图 ![**替代**说明](https://evil.com/a.png) 和 ![嵌套[链接](https://evil.com)](https://evil.com/b.png) 和 ![](https://evil.com/empty.png)";
    let (result, html) = render_comment(src, &[]).unwrap();

    assert!(!html.contains("<img"));
    assert!(!html.contains("<a"));
    assert!(!html.contains("evil.com"));
    assert!(html.contains("替代说明"));
    assert!(html.contains("嵌套链接"));
    assert_eq!(result.images.len(), 3);
    assert!(result.links.is_empty());
    assert!(result.prose_text.contains("替代说明"));
}

#[test]
fn validates_links_origins_protocols_and_rel() {
    let src = concat!(
        "[站内相对](/posts/hello#sec)\n",
        "[站内绝对](https://blog.example.com/posts/1)\n",
        "[不同协议](http://blog.example.com/posts/1)\n",
        "[外链](https://example.org/a?x=1)\n",
        "自动 https://auto.example.org/path\n",
        "<https://angle.example.org>\n",
        "[协议相对](//evil.example.com/x)\n",
        "[反斜杠](/\\evil.example.com/x)\n",
        "[危险JS](javascript:alert(1))\n",
        "[危险Data](data:text/html,<script>alert(1)</script>)\n",
        "[无协议相对](evil.example.com)\n",
        "邮箱 user@example.com\n",
        "凭证 [cred](https://blog.example.com@evil.example.com/p)\n",
        "代码 `https://code.example.org`\n",
    );
    let (result, html) = render_comment(src, &origins(&["https://blog.example.com"])).unwrap();

    assert!(
        html.contains("<a href=\"/posts/hello#sec\">站内相对</a>"),
        "{}",
        html
    );
    assert!(
        html.contains("<a href=\"https://blog.example.com/posts/1\">站内绝对</a>"),
        "{}",
        html
    );
    assert!(
        html.contains(
            "<a href=\"http://blog.example.com/posts/1\" rel=\"nofollow ugc noopener noreferrer\">不同协议</a>"
        ),
        "{}",
        html
    );
    assert!(
        html.contains(
            "<a href=\"https://example.org/a?x=1\" rel=\"nofollow ugc noopener noreferrer\">外链</a>"
        ),
        "{}",
        html
    );
    assert!(
        html.contains(
            "<a href=\"https://auto.example.org/path\" rel=\"nofollow ugc noopener noreferrer\">https://auto.example.org/path</a>"
        ),
        "{}",
        html
    );
    assert!(
        html.contains(
            "<a href=\"https://angle.example.org/\" rel=\"nofollow ugc noopener noreferrer\">https://angle.example.org</a>"
        ),
        "{}",
        html
    );
    for forbidden in [
        "href=\"javascript:",
        "href=\"data:",
        "href=\"mailto:",
        "//evil.example.com",
        "/%5Cevil.example.com",
        "href=\"evil.example.com\"",
        "href=\"https://code.example.org",
    ] {
        assert!(
            !html.contains(forbidden),
            "forbidden {forbidden} in:\n{}",
            html
        );
    }
    assert!(html.contains("协议相对"));
    assert!(html.contains("反斜杠"));
    assert!(html.contains("危险JS"));
    assert!(html.contains("user@example.com"));

    assert_eq!(
        result.links,
        vec![
            PyCommentLink {
                url: "/posts/hello#sec".to_owned(),
                is_external: false,
            },
            PyCommentLink {
                url: "https://blog.example.com/posts/1".to_owned(),
                is_external: false,
            },
            PyCommentLink {
                url: "http://blog.example.com/posts/1".to_owned(),
                is_external: true,
            },
            PyCommentLink {
                url: "https://example.org/a?x=1".to_owned(),
                is_external: true,
            },
            PyCommentLink {
                url: "https://auto.example.org/path".to_owned(),
                is_external: true,
            },
            PyCommentLink {
                url: "https://angle.example.org/".to_owned(),
                is_external: true,
            },
            PyCommentLink {
                url: "https://blog.example.com@evil.example.com/p".to_owned(),
                is_external: true,
            },
        ]
    );
    assert!(!result.prose_text.contains("code.example.org"));
    assert!(result.code_text.contains("https://code.example.org"));
}

#[test]
fn sanitizer_strips_disallowed_tags_attributes_and_classes() {
    let dirty = concat!(
        "<div id=\"x\" style=\"color:red\" data-foo=\"bar\" onclick=\"alert(1)\">div</div>",
        "<svg onload=\"alert(1)\"><path d=\"M0 0\"></path></svg>",
        "<form action=\"/x\"><input type=\"text\"></form>",
        "<iframe src=\"https://evil.com\"></iframe>",
        "<span class=\"heimu evil syntect-keyword syntect-BAD\" style=\"color:red\" data-x=\"1\">ok</span>",
        "<details class=\"spoiler evil\" open><summary id=\"s\">t</summary><p class=\"x\">b</p></details>",
        "<code class=\"syntect-code language-rust evil\">c</code>",
        "<a href=\"//evil.com\" rel=\"evil\" target=\"_blank\" onclick=\"x\">bad</a>",
        "<a href=\"/ok\" rel=\"nofollow ugc noopener noreferrer\" title=\"t\">good</a>",
    );
    let cleaned = sanitizer::clean(dirty, false);

    for forbidden in [
        "<div",
        "<svg",
        "<form",
        "<input",
        "<iframe",
        "id=",
        "style=",
        "data-foo",
        "data-x",
        "onclick",
        "onload",
        "target=",
        "title=",
        "<details class=\"spoiler\" open",
        "<details open",
        "evil",
        "syntect-BAD",
        "//evil.com",
    ] {
        assert!(!cleaned.contains(forbidden), "{forbidden}: {cleaned}");
    }
    assert!(cleaned.contains("<span class=\"heimu syntect-keyword\">ok</span>"));
    assert!(cleaned.contains("<details class=\"spoiler\"><summary>t</summary><p>b</p></details>"));
    assert!(cleaned.contains("<code class=\"syntect-code language-rust\">c</code>"));
    assert!(cleaned.contains("<a href=\"/ok\" rel=\"nofollow ugc noopener noreferrer\">good</a>"));
}

#[test]
fn enforces_nesting_highlight_budget_and_output_size_limits() {
    let nested_quotes = format!("{}deep", "> ".repeat(60));
    let (_, nested_res) = render_comment(&nested_quotes, &[]).unwrap();
    assert!(nested_res.matches("<blockquote>").count() <= MAX_COMMENT_NESTING as usize);

    let huge_line_spec = "```rust {1-999999999}\nfn main() {}\n```";
    let (_, spec_res) = render_comment(huge_line_spec, &[]).unwrap();
    assert!(spec_res.contains("language-rust"));
    assert!(!spec_res.contains("syntect-line-highlighted"));

    let mut many_blocks = String::new();
    for i in 0..12 {
        many_blocks.push_str(&format!("```rust\nlet x{i} = {i};\n```\n\n"));
    }
    let (_, blocks_res) = render_comment(&many_blocks, &[]).unwrap();
    assert_eq!(
        blocks_res.matches("syntect-code").count(),
        MAX_HIGHLIGHT_BLOCKS
    );
    assert_eq!(blocks_res.matches("language-rust").count(), 12);

    let long_line = format!("```rust\nlet s = \"{}\";\n```", "a".repeat(600));
    let (_, long_line_res) = render_comment(&long_line, &[]).unwrap();
    assert!(!long_line_res.contains("syntect-code"));
    assert!(long_line_res.contains("<pre><code class=\"language-rust\">"));

    let total_budget_src = format!(
        "```rust\n{}\n```\n\n```rust\n{}\n```\n\n```rust\n{}\n```\n",
        "let some_variable_a = 1234567890_u64;\n".repeat(45),
        "let some_variable_b = 1234567890_u64;\n".repeat(45),
        "let some_variable_c = 1234567890_u64;\n".repeat(45),
    );
    let (_, total_budget_res) = render_comment(&total_budget_src, &[]).unwrap();
    assert_eq!(total_budget_res.matches("syntect-code").count(), 2);
    assert_eq!(total_budget_res.matches("language-rust").count(), 3);

    let mut nested_spoilers = String::new();
    for i in 0..30 {
        nested_spoilers.push_str(&format!("{}spoiler\n", ":".repeat(33 - i)));
    }
    nested_spoilers.push_str("deep\n");
    for i in (0..30).rev() {
        nested_spoilers.push_str(&format!("{}\n", ":".repeat(33 - i)));
    }
    let (_, nested_spoiler_res) = render_comment(&nested_spoilers, &[]).unwrap();
    assert!(nested_spoiler_res.matches("<details").count() <= MAX_COMMENT_NESTING as usize);

    let too_large_input = "a".repeat(MAX_COMMENT_INPUT_BYTES + 1);
    assert!(matches!(
        render_comment(&too_large_input, &[]),
        Err(MarkdownError::CommentInputTooLarge)
    ));

    let document = COMMENT_PARSER.parse(&"hello world ".repeat(10));
    assert!(matches!(
        finish_comment(document, Vec::new(), 32),
        Err(MarkdownError::CommentOutputTooLarge)
    ));
}

#[test]
fn ignores_spoiler_markers_in_fenced_code() {
    for marker in ["```", "~~~"] {
        let src = format!(
            ":::spoiler\n{marker}{marker}text\n{marker}\n:::\n:::spoiler\n{marker}{marker}\nsecret\n:::\npublic"
        );
        let (result, html) = render_comment(&src, &[]).unwrap();
        assert_eq!(result.code_text, format!("{marker}\n:::\n:::spoiler"));
        assert!(
            html.ends_with("<p>secret</p>\n</details>\n<p>public</p>\n"),
            "{}",
            html
        );
    }
}

#[test]
fn handles_spoiler_edge_cases_and_entities() {
    let src = ":::spoiler{title=\"<script>x</script> & 结局\"}\n行内 ||**a & b**||\n:::\n\n:::spoiler\n默认标题\n:::";
    let (_, html) = render_comment(src, &[]).unwrap();
    assert!(html.contains(
        "<details class=\"spoiler\"><summary>&lt;script&gt;x&lt;/script&gt; &amp; 结局</summary>"
    ));
    assert!(html.contains("<span class=\"heimu\"><strong>a &amp; b</strong></span>"));
    assert!(html.contains("<details class=\"spoiler\"><summary>spoiler</summary>"));
}
