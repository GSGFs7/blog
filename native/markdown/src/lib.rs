mod annotation;
pub(crate) mod builder;
mod code_language;
pub(crate) mod comment;
mod domain_wrapper;
mod error;
mod frontmatter;
mod image_optimizer;
mod image_size;
mod image_wrapper;
mod larger;
pub(crate) mod markdown_it_py;
mod sanitizer;
mod solid_island;
mod spoiler;
mod suffix;
mod terminal;
#[cfg(test)]
mod test_support;
mod text;
pub(crate) mod types;
mod utils;

use pyo3::prelude::*;

use crate::comment::{PyCommentImage, PyCommentLink, PyCommentRenderPlan};
use crate::markdown_it_py::PyMarkdownIt;
use crate::types::PyRenderPlan;

#[pymodule]
fn _markdown_it_rs_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PyMarkdownIt>()?;
    m.add_class::<PyRenderPlan>()?;
    m.add_class::<PyCommentImage>()?;
    m.add_class::<PyCommentLink>()?;
    m.add_class::<PyCommentRenderPlan>()?;
    Ok(())
}
