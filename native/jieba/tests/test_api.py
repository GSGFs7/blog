from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase

from jieba_rs_py import extract_keywords, tokenize


class JiebaTests(TestCase):
    def test_search_tokens(self):
        self.assertEqual(tokenize(""), "")
        tokens = tokenize("中文搜索引擎 Markdown-it-rs 2026-12-27").split()
        for word in ("搜索", "引擎", "Markdown", "it", "rs", "2026"):
            self.assertIn(word, tokens)

    def test_keywords(self):
        self.assertEqual(extract_keywords(""), [])
        self.assertEqual(extract_keywords("全文搜索", top_k=0), [])
        words = extract_keywords("数据库 数据库 数据库 全文搜索", top_k=1)
        self.assertEqual(words, ["数据库"])

    def test_shared_dictionary(self):
        text = "数据库搜索引擎 Rust-Python"
        with ThreadPoolExecutor(max_workers=4) as pool:
            tokens = list(pool.map(tokenize, [text] * 16))
            keywords = list(pool.map(extract_keywords, [text] * 16))
        self.assertEqual(tokens, [tokenize(text)] * 16)
        self.assertEqual(keywords, [extract_keywords(text)] * 16)
