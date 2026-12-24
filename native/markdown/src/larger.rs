use markdown_it::plugin::PluginSpec;

#[derive(Debug)]
struct InlineLarger;

pub(crate) fn plugin() -> PluginSpec {
    PluginSpec::new("inline_larger")
        .inline_pair::<InlineLarger>()
        .delimiter::<'+', 2, true>()
        .value(|| InlineLarger)
        .render_html(|_, html| {
            let children = html.render_children();
            html.element("span").class("md-larger").raw(children);
        })
        .finish()
}

#[cfg(test)]
mod tests {
    use crate::builder::{build, build_text};
    use crate::sanitizer::sanitize;

    #[test]
    fn renders_inline_larger_and_nested_levels() {
        let parser = build();
        for (source, expected) in [
            (
                "前++放大++后",
                "<p>前<span class=\"md-larger\">放大</span>后</p>\n",
            ),
            (
                "++++更大++++",
                "<p><span class=\"md-larger\"><span class=\"md-larger\">更大</span></span></p>\n",
            ),
            (
                "++++++特大++++++",
                "<p><span class=\"md-larger\"><span class=\"md-larger\"><span class=\"md-larger\">特大</span></span></span></p>\n",
            ),
            (
                "++外 ++内++ 外++",
                "<p><span class=\"md-larger\">外 <span class=\"md-larger\">内</span> 外</span></p>\n",
            ),
            (
                "++**粗体**与*斜体*++",
                "<p><span class=\"md-larger\"><strong>粗体</strong>与<em>斜体</em></span></p>\n",
            ),
            (
                "++一++、++二++",
                "<p><span class=\"md-larger\">一</span>、<span class=\"md-larger\">二</span></p>\n",
            ),
            (
                "++a & <b>内容</b>++",
                "<p><span class=\"md-larger\">a &amp; <b>内容</b></span></p>\n",
            ),
        ] {
            let html = parser.render(source);
            assert_eq!(html, expected, "{source}");
            assert_eq!(sanitize(&html), expected, "{source}");
        }
    }

    #[test]
    fn preserves_literal_pluses_code_and_toml_frontmatter() {
        let parser = build_text();
        for (source, expected) in [
            (r"\+\+内容\+\+", "<p>++内容++</p>\n"),
            ("`++内容++`", "<p><code>++内容++</code></p>\n"),
            ("```\n++内容++\n```", "<pre><code>++内容++\n</code></pre>\n"),
            ("++未闭合", "<p>++未闭合</p>\n"),
            ("1+1=2", "<p>1+1=2</p>\n"),
            ("单+加号+", "<p>单+加号+</p>\n"),
            ("++ 内容 ++", "<p>++ 内容 ++</p>\n"),
            (
                "+++\ntitle = '标题'\n+++\n++正文++",
                "<p><span class=\"md-larger\">正文</span></p>\n",
            ),
        ] {
            assert_eq!(parser.render(source), expected, "{source}");
        }
    }

    #[test]
    fn extracts_plain_text_without_markers() {
        let parser = build_text();
        assert_eq!(
            crate::text::extract(&parser.parse("前 ++放大++ ++++更大++++ 后")).unwrap(),
            "前 放大 更大 后"
        );
    }
}
