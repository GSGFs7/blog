from ._jieba_rs_py import extract_keywords, tokenize_document, tokenize_query

tokenize = tokenize_document

__all__ = ["extract_keywords", "tokenize", "tokenize_document", "tokenize_query"]
