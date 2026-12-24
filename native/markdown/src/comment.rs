mod code;
mod images;
mod inspect;
mod links;
mod parser;
mod sanitizer;
mod spoiler;

#[cfg(test)]
mod tests;

use std::sync::LazyLock;

use markdown_it::MarkdownIt;
use markdown_it::document::{Document, NodeId};
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use pyo3::types::{PyMapping, PyTuple};
use regex::Regex;

use crate::error::MarkdownError;
use crate::types::ImageMetadata;
use crate::utils::parse_image_metadata;

const MAX_COMMENT_NESTING: u32 = 20;
const MAX_COMMENT_INPUT_BYTES: usize = 65_536;
const MAX_COMMENT_RAW_HTML_BYTES: usize = 262_144;
const MAX_COMMENT_HTML_BYTES: usize = 131_072;

static COMMENT_PARSER: LazyLock<MarkdownIt> = LazyLock::new(parser::build);
static VISIBLE_CHARACTER: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"[^\s\p{Cc}\p{Cf}\p{Default_Ignorable_Code_Point}]").unwrap());

#[pyclass(name = "CommentLink", frozen, eq)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct PyCommentLink {
    #[pyo3(get)]
    url: String,
    #[pyo3(get)]
    is_external: bool,
}

#[pymethods]
impl PyCommentLink {
    fn __repr__(&self) -> String {
        format!(
            "CommentLink(url={:?}, is_external={})",
            self.url,
            if self.is_external { "True" } else { "False" }
        )
    }
}

#[pyclass(name = "CommentImage", frozen)]
#[derive(Debug, Clone)]
pub(crate) struct PyCommentImage {
    node: NodeId,
    #[pyo3(get)]
    url: String,
    #[pyo3(get)]
    alt: String,
}

#[pyclass(name = "CommentRenderPlan")]
pub(crate) struct PyCommentRenderPlan {
    document: Option<Document>,
    #[pyo3(get)]
    plain_text: String,
    #[pyo3(get)]
    prose_text: String,
    #[pyo3(get)]
    code_text: String,
    links: Vec<PyCommentLink>,
    images: Vec<PyCommentImage>,
}

#[pymethods]
impl PyCommentRenderPlan {
    #[getter]
    fn has_content(&self) -> bool {
        VISIBLE_CHARACTER.is_match(&self.plain_text)
    }

    #[getter]
    fn links<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        PyTuple::new(py, self.links.iter().cloned())
    }

    #[getter]
    fn images<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        PyTuple::new(py, self.images.iter().cloned())
    }

    #[pyo3(signature = (images = None))]
    fn finish(
        &mut self,
        py: Python<'_>,
        images: Option<&Bound<'_, PyMapping>>,
    ) -> PyResult<String> {
        if self.document.is_none() {
            return Err(PyRuntimeError::new_err(
                "comment render plan already finished",
            ));
        }
        let mut resolved = Vec::new();
        if let Some(images) = images {
            for image in &self.images {
                if images.contains(&image.url)? {
                    let metadata = parse_image_metadata(&image.url, &images.get_item(&image.url)?)?;
                    if images::valid_src(&metadata.src) {
                        resolved.push((image.node, metadata));
                    }
                }
            }
        }
        let document = self.document.take().expect("checked above");
        py.detach(move || finish_comment(document, resolved, MAX_COMMENT_HTML_BYTES))
            .map_err(MarkdownError::into_pyerr)
    }
}

pub(crate) fn prepare_comment(
    src: &str,
    site_origins: &[String],
) -> Result<PyCommentRenderPlan, MarkdownError> {
    if src.len() > MAX_COMMENT_INPUT_BYTES {
        return Err(MarkdownError::CommentInputTooLarge);
    }
    let allowed_origins = links::parse_site_origins(site_origins);
    let mut document = COMMENT_PARSER.parse(src);
    let extracted = inspect::normalize(&mut document, &allowed_origins);
    Ok(PyCommentRenderPlan {
        document: Some(document),
        plain_text: extracted.plain_text,
        prose_text: extracted.prose_text,
        code_text: extracted.code_text,
        links: extracted.links,
        images: extracted.images,
    })
}

fn finish_comment(
    mut document: Document,
    resolved: Vec<(NodeId, ImageMetadata)>,
    max_html_bytes: usize,
) -> Result<String, MarkdownError> {
    let has_images = !resolved.is_empty();
    for (node, metadata) in resolved {
        document.node_mut(node).ext_mut().insert(metadata);
    }
    let raw_html = COMMENT_PARSER.render_document(&document, "html");
    if raw_html.len() > MAX_COMMENT_RAW_HTML_BYTES {
        return Err(MarkdownError::CommentOutputTooLarge);
    }

    let html = sanitizer::clean(&raw_html, has_images);
    if html.len() > max_html_bytes {
        return Err(MarkdownError::CommentOutputTooLarge);
    }

    Ok(html)
}
