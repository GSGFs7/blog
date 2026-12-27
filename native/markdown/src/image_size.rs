use markdown_it::MarkdownIt;
use markdown_it::document::edit::EditBatch;
use markdown_it::document::{NodeId, Text};
use markdown_it::parser::core::{CoreRule, CoreState};
use markdown_it::plugins::cmark::inline::image::Image;

const MAX_IMAGE_WIDTH_PX: u32 = 4096;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ImageSize {
    Px(u32),
    Percent(u32),
    Full,
}

impl ImageSize {
    fn parse(spec: &str) -> Option<Self> {
        if spec == "full" {
            return Some(Self::Full);
        }
        if let Some(digits) = spec.strip_suffix('%') {
            let value = parse_positive_digits(digits)?;
            return (1..=100).contains(&value).then_some(Self::Percent(value));
        }
        let digits = spec.strip_suffix("px").unwrap_or(spec);
        let value = parse_positive_digits(digits)?;
        (1..=MAX_IMAGE_WIDTH_PX)
            .contains(&value)
            .then_some(Self::Px(value))
    }

    fn data_value(self) -> String {
        match self {
            Self::Px(px) => format!("{px}px"),
            Self::Percent(pct) => format!("{pct}%"),
            Self::Full => "full".to_owned(),
        }
    }

    fn style_value(self) -> Option<String> {
        match self {
            Self::Px(px) => Some(format!("width:{px}px")),
            Self::Percent(pct) => Some(format!("width:{pct}%")),
            Self::Full => None,
        }
    }
}

fn parse_positive_digits(digits: &str) -> Option<u32> {
    if digits.is_empty()
        || digits.starts_with('0')
        || !digits.bytes().all(|byte| byte.is_ascii_digit())
    {
        return None;
    }
    digits.parse::<u32>().ok()
}

pub(crate) fn is_valid_size_attr(value: &str) -> bool {
    ImageSize::parse(value).is_some()
}

pub(crate) fn add(md: &mut MarkdownIt) {
    md.add_rule_instance(ImageSizeRule).after_named("inline");
}

struct ImageSizeRule;

impl CoreRule for ImageSizeRule {
    const NAMES: &'static [&'static str] = &["image_size"];

    fn run(&self, state: &mut CoreState<'_>) {
        let document = &mut *state.document;
        let mut updates: Vec<(NodeId, NodeId, String, ImageSize)> = Vec::new();

        for node in document.subtree(document.root()) {
            if !node.is::<Image>() {
                continue;
            }
            let Some(&last_child) = node.children().last() else {
                continue;
            };
            let Some(text) = document.node(last_child).cast::<Text>() else {
                continue;
            };
            let Some((prefix, spec)) = text.as_str().rsplit_once('|') else {
                continue;
            };
            let Some(size) = ImageSize::parse(spec) else {
                continue;
            };
            updates.push((node.id(), last_child, prefix.to_owned(), size));
        }

        if updates.is_empty() {
            return;
        }

        let mut edits = EditBatch::new();
        for (image_id, child_id, prefix, size) in updates {
            edits.replace_value(child_id, Text::new(prefix));
            let attrs = document.node_mut(image_id).attrs_mut();
            attrs.push(("data-md-size".to_owned(), size.data_value()));
            if let Some(style) = size.style_value() {
                attrs.push(("style".to_owned(), style));
            }
        }
        edits.commit(document);
    }
}

#[cfg(test)]
mod tests {
    use std::collections::HashMap;

    use crate::builder::{build, build_text};
    use crate::sanitizer::sanitize;
    use crate::suffix;
    use crate::types::ImageMetadata;

    #[test]
    fn parses_pixel_percent_and_full_sizes_in_markdown_images() {
        let parser = build();
        for (source, expected) in [
            (
                "![巨石|320](card.png)",
                "<p><img data-md-size=\"320px\" style=\"width:320px\" src=\"card.png\" alt=\"巨石\"></p>\n",
            ),
            (
                "![巨石|320px](card.png)",
                "<p><img data-md-size=\"320px\" style=\"width:320px\" src=\"card.png\" alt=\"巨石\"></p>\n",
            ),
            (
                "![巨石|50%](card.png)",
                "<p><img data-md-size=\"50%\" style=\"width:50%\" src=\"card.png\" alt=\"巨石\"></p>\n",
            ),
            (
                "![巨石|full](card.png)",
                "<p><img data-md-size=\"full\" src=\"card.png\" alt=\"巨石\"></p>\n",
            ),
            (
                "![|280](card.png)",
                "<p><img data-md-size=\"280px\" style=\"width:280px\" src=\"card.png\" alt=\"\"></p>\n",
            ),
            (
                "![*巨石*|300](card.png \"自定义标题\")",
                "<p><img data-md-size=\"300px\" style=\"width:300px\" src=\"card.png\" alt=\"巨石\" title=\"自定义标题\"></p>\n",
            ),
        ] {
            let html = parser.render(source);
            assert_eq!(html, expected, "{source}");
            assert_eq!(sanitize(&html), expected, "{source}");
        }
    }

    #[test]
    fn preserves_escaped_pipes_and_non_size_suffixes() {
        let parser = build_text();
        for (source, expected_alt) in [
            (r"![巨石\|320](card.png)", "巨石|320"),
            ("![标题 | 2026](card.png)", "标题 | 2026"),
            ("![A | B](card.png)", "A | B"),
            ("![巨石|0](card.png)", "巨石|0"),
            ("![巨石|00](card.png)", "巨石|00"),
            ("![巨石|5000](card.png)", "巨石|5000"),
            ("![巨石|101%](card.png)", "巨石|101%"),
            ("![巨石|0%](card.png)", "巨石|0%"),
            ("![巨石|320 ](card.png)", "巨石|320 "),
            ("![巨石|wide](card.png)", "巨石|wide"),
        ] {
            let html = parser.render(source);
            assert!(!html.contains("data-md-size"), "{source}: {html}");
            assert!(
                html.contains(&format!("alt=\"{expected_alt}\"")),
                "{source}: {html}"
            );
        }
    }

    #[test]
    fn works_with_suffix_pipeline_and_strips_size_from_plain_text() {
        let checksum = "b".repeat(64);
        let images = HashMap::from([(
            checksum.clone(),
            ImageMetadata {
                src: "/media/card.jpg".to_owned(),
                avif_src: None,
                webp_src: Some("/media/card.webp".to_owned()),
                width: Some(900),
                height: Some(1250),
                placeholder: Some("data:image/webp;base64,eA==".to_owned()),
            },
        )]);

        let parser = build();
        let sized_html = suffix::rewrite(
            &parser.render(&format!("![巨石|320]({checksum})")),
            &images,
            &[],
            None,
        )
        .unwrap();
        assert!(sized_html.contains("data-caption=\"巨石\""));
        assert!(sized_html.contains("data-md-size=\"320px\""));
        assert!(sized_html.contains("width=\"900\""));
        assert!(sized_html.contains("height=\"1250\""));
        assert!(sized_html.contains(
            "width:320px;background-image:url(data:image/webp;base64,eA==);background-size:cover"
        ));
        assert!(!sized_html.contains("--md-img-ratio"));

        let default_html = suffix::rewrite(
            &parser.render(&format!("![巨石]({checksum})")),
            &images,
            &[],
            None,
        )
        .unwrap();
        assert!(default_html.contains("--md-img-ratio:0.72"));
        assert!(!default_html.contains("data-md-size"));

        let full_html = suffix::rewrite(
            &parser.render(&format!("![巨石|full]({checksum})")),
            &images,
            &[],
            None,
        )
        .unwrap();
        assert!(full_html.contains("data-md-size=\"full\""));
        assert!(!full_html.contains("--md-img-ratio"));

        let table_html = parser.render("| Col |\n| --- |\n| ![巨石\\|320](card.png) |");
        assert!(table_html.contains("data-md-size=\"320px\""));
        assert!(table_html.contains("alt=\"巨石\""));

        assert_eq!(
            sanitize("<img src=\"x.png\" data-md-size=\"evil\">"),
            "<img src=\"x.png\">"
        );
        assert_eq!(
            sanitize("<img src=\"x.png\" data-md-size=\"320px\">"),
            "<img src=\"x.png\" data-md-size=\"320px\">"
        );

        let text_parser = build_text();
        assert_eq!(
            crate::text::extract(&text_parser.parse("前 ![巨石|320](card.png) 后")).unwrap(),
            "前  后"
        );
    }
}
