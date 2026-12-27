use std::collections::HashSet;
use std::sync::LazyLock;

use jieba_rs::{Jieba, KeywordExtract, TfIdf};
use pyo3::prelude::*;
use regex::Regex;

static JIEBA: LazyLock<Jieba> = LazyLock::new(Jieba::new);
static TFIDF: LazyLock<TfIdf> = LazyLock::new(TfIdf::default);

static TECH_WORD: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i-u)\bc(?:\+\+|#)|\b(?:node|vue)\.?js\b|\B\.net\b").unwrap());

fn normalize(text: &str) -> String {
    let text = text.replace('-', " ");
    TECH_WORD
        .replace_all(&text, |caps: &regex::Captures<'_>| {
            match caps[0].to_ascii_lowercase().as_str() {
                "c++" => " cplusplus ",
                "c#" => " csharp ",
                ".net" => " dotnet ",
                "node.js" | "nodejs" => " node js ",
                "vue.js" | "vuejs" => " vue js ",
                _ => unreachable!(),
            }
        })
        .into_owned()
}

fn tokens(text: &str, document: bool) -> String {
    let normalized = normalize(text);
    let mut words: Vec<_> = JIEBA
        .cut_for_search(&normalized, true)
        .into_iter()
        .map(|t| t.word)
        .filter(|w| !w.trim().is_empty())
        .collect();
    if document {
        let mut known: HashSet<_> = words.iter().copied().collect();
        for token in JIEBA.cut_all(&normalized) {
            let word = token.word;
            if !word.is_ascii() && word.chars().nth(1).is_some() && known.insert(word) {
                words.push(word);
            }
        }
        for index in 0..words.len() {
            let mut host = words[index];
            if !host.contains('.')
                || host.len() > 253
                || !host
                    .rsplit('.')
                    .next()
                    .is_some_and(|s| s.bytes().all(|b| b.is_ascii_alphabetic()))
            {
                continue;
            }
            while let Some((_, suffix)) = host.split_once('.') {
                if !suffix.contains('.') {
                    break;
                }
                if known.insert(suffix) {
                    words.push(suffix);
                }
                host = suffix;
            }
        }
    }
    words.join(" ")
}

#[pyfunction]
fn tokenize_document(py: Python<'_>, text: &str) -> String {
    py.detach(|| tokens(text, true))
}

#[pyfunction]
fn tokenize_query(py: Python<'_>, text: &str) -> String {
    py.detach(|| tokens(text, false))
}

#[pyfunction(signature = (text, top_k=5))]
fn extract_keywords(py: Python<'_>, text: &str, top_k: usize) -> Vec<String> {
    if top_k == 0 || text.is_empty() {
        return Vec::new();
    }
    py.detach(|| {
        TFIDF
            .extract_keywords(&JIEBA, text, top_k, vec![])
            .into_iter()
            .map(|keyword| keyword.keyword)
            .collect()
    })
}

#[pymodule]
fn _jieba_rs_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(tokenize_document, m)?)?;
    m.add_function(wrap_pyfunction!(tokenize_query, m)?)?;
    m.add_function(wrap_pyfunction!(extract_keywords, m)?)
}

#[cfg(test)]
mod tests {
    use super::tokens;

    #[test]
    fn only_documents_expand_overlapping_words_and_domain_suffixes() {
        for (text, extra) in [
            ("软件开发工具", "软件开发"),
            ("docs.python.org", "python.org"),
        ] {
            assert!(tokens(text, true).split_whitespace().any(|w| w == extra));
            assert!(!tokens(text, false).split_whitespace().any(|w| w == extra));
        }
    }

    #[test]
    fn aliases_respect_word_boundaries() {
        assert_eq!(tokens("C++与C#", false), "cplusplus 与 csharp");
        assert_eq!(tokens(".NET", false), "dotnet");
        assert!(!tokens(".network", false).contains("dotnet"));
        assert_eq!(tokens("Node.js", false), tokens("NodeJS", false));
    }

    #[test]
    fn search_includes_shorter_words() {
        let tokens = tokens("搜索引擎", false);
        for expected in ["搜索", "引擎", "搜索引擎"] {
            assert!(tokens.split_whitespace().any(|word| word == expected));
        }
    }

    #[test]
    fn delimiters_are_consistent() {
        assert_eq!(
            tokens("Markdown-it-rs\n2026-12-25", false),
            tokens(" Markdown  it rs 2026 12 25 ", false)
        );
        assert_eq!(tokens(" \n\t---", false), "");
    }
}
