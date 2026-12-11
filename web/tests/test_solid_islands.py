from unittest.mock import patch

from django.template import Context, Template
from django.test import SimpleTestCase, override_settings


class SolidIslandsTestCase(SimpleTestCase):
    manifest = {
        "islands": {
            "Counter": {
                "props": {"initial": 0, "label": "default"},
                "html": "<div><span>Count: 0</span></div>",
            }
        }
    }

    @override_settings(SOLID_ISLANDS_SSR=False)
    def test_client_rendered_wrapper_does_not_load_manifest(self):
        template = Template(
            "{% load solid_islands %}{% solid_island 'Counter' initial=3 %}"
        )
        rendered = template.render(Context({}))

        self.assertIn('data-solid-island="Counter"', rendered)
        self.assertNotIn("data-solid-ssr", rendered)
        self.assertIn("&quot;initial&quot;:3", rendered)
        self.assertNotIn("Count: 0", rendered)

    @override_settings(SOLID_ISLANDS_SSR=True)
    @patch("web.templatetags.solid_islands._load_manifest")
    def test_comment_island_renders_on_the_client_with_ssr_enabled(self, load_manifest):
        load_manifest.return_value = self.manifest
        template = Template("{% load solid_islands %}{% solid_island 'Comment' id=3 %}")
        rendered = template.render(Context({}))

        load_manifest.assert_called_once()
        self.assertIn('data-solid-island="Comment"', rendered)
        self.assertNotIn("data-solid-ssr", rendered)
        self.assertIn("&quot;id&quot;:3", rendered)

    @override_settings(SOLID_ISLANDS_SSR=True)
    @patch("web.templatetags.solid_islands._load_manifest")
    def test_server_rendered_wrapper_uses_manifest(self, load_manifest):
        load_manifest.return_value = self.manifest
        template = Template("{% load solid_islands %}{% solid_island 'Counter' %}")
        rendered = template.render(Context({}))

        load_manifest.assert_called_once()
        self.assertIn('data-solid-island="Counter"', rendered)
        self.assertIn("data-solid-ssr", rendered)
        self.assertIn("&quot;initial&quot;:0", rendered)
        self.assertIn("&quot;label&quot;:&quot;default&quot;", rendered)
        self.assertIn("<span>Count: 0</span>", rendered)

    @override_settings(SOLID_ISLANDS_SSR=True)
    @patch("web.templatetags.solid_islands._load_manifest")
    def test_template_props_override_manifest_defaults(self, load_manifest):
        load_manifest.return_value = self.manifest
        template = Template(
            "{% load solid_islands %}"
            "{% solid_island 'Counter' initial=1024 label=label %}"
        )
        rendered = template.render(Context({"label": "custom"}))

        self.assertIn("&quot;initial&quot;:1024", rendered)
        self.assertIn("&quot;label&quot;:&quot;custom&quot;", rendered)

    @override_settings(SOLID_ISLANDS_SSR=True)
    @patch("web.templatetags.solid_islands._load_manifest")
    def test_props_are_escaped_inside_the_data_attribute(self, load_manifest):
        load_manifest.return_value = self.manifest
        template = Template(
            "{% load solid_islands %}{% solid_island 'Counter' label=label %}"
        )
        rendered = template.render(Context({"label": '"><script>alert(1)</script>'}))

        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)

    @override_settings(DEBUG=False, SOLID_ISLANDS_SSR=False, STATIC_URL="/static/")
    @patch("web.vite_manifest._read_manifest")
    def test_page_registry_includes_only_requested_known_islands(self, load_manifest):
        load_manifest.return_value = {
            "web/typescript/core/islands/bootstrap.tsx": {
                "file": "bootstrap-111.js",
                "imports": ["_web-222.js"],
            },
            "_web-222.js": {"file": "web-222.js"},
            "island-loader:Counter": {
                "file": "island-Counter-123.js",
                "dynamicImports": ["web/typescript/islands/Counter/Counter.island.tsx"],
            },
            "web/typescript/islands/Counter/Counter.island.tsx": {
                "file": "Counter.island-123.js",
            },
            "island-loader:Chart": {
                "file": "island-Chart-456.js",
                "dynamicImports": ["web/typescript/islands/Chart/Chart.island.tsx"],
            },
            "web/typescript/islands/Chart/Chart.island.tsx": {
                "file": "Chart.island-456.js",
            },
            "island-loader:WIP": {"file": "island-WIP-789.js"},
        }
        template = Template(
            "{% load solid_islands %}{% island_registry %}"
            "{% solid_island 'Counter' %}"
            '<div data-solid-island="Chart"></div>'
            '<span data-solid-island="Chart"></span>'
            '<span data-solid-island="Unknown"></span>'
            "<pre>&lt;div data-solid-island=&quot;WIP&quot;&gt;</pre>"
            "{% endisland_registry %}"
        )

        rendered = template.render(Context())

        load_manifest.assert_called_once()
        self.assertIn('<div data-solid-island="Counter"', rendered)
        for file in (
            "bootstrap-111.js",
            "web-222.js",
            "island-Counter-123.js",
            "Counter.island-123.js",
            "island-Chart-456.js",
            "Chart.island-456.js",
        ):
            self.assertIn(
                f'<link rel="modulepreload" href="/static/dist/{file}" crossorigin>',
                rendered,
            )
        self.assertNotIn("island-WIP-789.js", rendered)
        self.assertIn(
            '<template id="app-island-registry" '
            'data-modules="{&quot;Counter&quot;:&quot;/static/dist/island-Counter-123.js&quot;,'
            '&quot;Chart&quot;:&quot;/static/dist/island-Chart-456.js&quot;}"></template>',
            rendered,
        )

    @patch("web.vite_manifest._read_manifest")
    def test_without_islands_omits_the_registry(self, load_manifest):
        template = Template(
            "{% load solid_islands %}{% island_registry %}"
            "<p>Article</p>"
            "{% endisland_registry %}"
        )

        self.assertEqual(template.render(Context()), "<p>Article</p>")
        load_manifest.assert_not_called()

    @override_settings(DEBUG=False, SOLID_ISLANDS_SSR=False, STATIC_URL="/static/")
    @patch("web.vite_manifest._read_manifest")
    def test_page_registry_includes_behaviors_and_implicit_image_placeholder(
        self, load_manifest
    ):
        load_manifest.return_value = {
            "behavior-loader:article": {
                "file": "behavior-article-111.js",
                "dynamicImports": [
                    "web/typescript/features/article/article.behavior.ts"
                ],
            },
            "web/typescript/features/article/article.behavior.ts": {
                "file": "article.behavior-111.js",
            },
            "behavior-loader:mobile-decoration": {
                "file": "behavior-mobile-decoration-222.js",
                "dynamicImports": [
                    "web/typescript/features/common/mobile-decoration.behavior.ts"
                ],
            },
            "web/typescript/features/common/mobile-decoration.behavior.ts": {
                "file": "mobile-decoration.behavior-222.js",
            },
            "behavior-loader:image-placeholder": {
                "file": "behavior-image-placeholder-333.js",
                "dynamicImports": [
                    "web/typescript/features/common/image-placeholder.behavior.ts"
                ],
            },
            "web/typescript/features/common/image-placeholder.behavior.ts": {
                "file": "image-placeholder.behavior-333.js",
            },
            "behavior-loader:unused": {"file": "behavior-unused-999.js"},
        }
        template = Template(
            "{% load solid_islands %}{% island_registry %}"
            '<article data-behavior="article mobile-decoration unknown">'
            '<img class="cover image-placeholder" src="/pic.jpg">'
            "</article>"
            "{% endisland_registry %}"
        )

        rendered = template.render(Context())

        load_manifest.assert_called_once()
        self.assertNotIn("app-island-registry", rendered)
        self.assertNotIn("behavior-unused-999.js", rendered)
        for file in (
            "behavior-article-111.js",
            "article.behavior-111.js",
            "behavior-mobile-decoration-222.js",
            "mobile-decoration.behavior-222.js",
            "behavior-image-placeholder-333.js",
            "image-placeholder.behavior-333.js",
        ):
            self.assertIn(
                f'<link rel="modulepreload" href="/static/dist/{file}" crossorigin>',
                rendered,
            )
        self.assertIn(
            '<template id="app-behavior-registry" '
            'data-modules="{&quot;article&quot;:&quot;/static/dist/behavior-article-111.js&quot;,'
            "&quot;mobile-decoration&quot;:&quot;/static/dist/behavior-mobile-decoration-222.js&quot;,"
            '&quot;image-placeholder&quot;:&quot;/static/dist/behavior-image-placeholder-333.js&quot;}">'
            "</template>",
            rendered,
        )
