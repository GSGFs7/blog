from django.template import Context, Template
from django.test import SimpleTestCase

from web.templatetags.icons import ICONS_DIR, icon


class IconTemplateTagTests(SimpleTestCase):
    def test_renders_icon_with_size_and_class(self):
        template = Template(
            '{% load icons %}{% icon "calendar" size=16 class="mr-1 shrink-0" %}'
        )
        rendered = template.render(Context())

        self.assertIn("<svg", rendered)
        self.assertIn('width="16"', rendered)
        self.assertIn('height="16"', rendered)
        self.assertIn('class="mr-1 shrink-0"', rendered)
        self.assertIn('aria-hidden="true"', rendered)
        self.assertIn('viewBox="0 0 24 24"', rendered)

    def test_aria_label_sets_role_img_without_aria_hidden(self):
        rendered = icon("info", size=20, aria_label="图片信息")

        self.assertIn('aria-label="图片信息"', rendered)
        self.assertIn('role="img"', rendered)
        self.assertNotIn("aria-hidden", rendered)

    def test_rejects_invalid_and_missing_names(self):
        with self.assertRaises(ValueError):
            icon("../navbar")
        with self.assertRaises(ValueError):
            icon("does-not-exist")

    def test_all_registered_svg_files_render(self):
        svg_files = sorted(ICONS_DIR.glob("*.svg"))
        self.assertGreater(len(svg_files), 0)

        for svg_file in svg_files:
            rendered = icon(svg_file.stem)
            self.assertTrue(rendered.startswith("<svg"))
            self.assertTrue(rendered.endswith("</svg>"))
