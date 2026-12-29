import unittest

from markdown_it_rs_py import MarkdownIt


class SyntaxHighlightingTests(unittest.TestCase):
    def test_syntax_highlighting(self):
        html = MarkdownIt().prepare("```rust\nfn main() {}\n```").finish()

        self.assertIn('<code class="language-rust">', html)
        self.assertIn('<span class="limn-kwd">fn</span>', html)
        self.assertNotIn("style=", html)


if __name__ == "__main__":
    unittest.main()
