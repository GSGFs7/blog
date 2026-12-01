from tempfile import TemporaryDirectory

from django.test import SimpleTestCase, override_settings

from api.widgets import MarkdownEditorWidget
from web.vite_manifest import clear_vite_manifest_cache


class MarkdownEditorWidgetTests(SimpleTestCase):
    def tearDown(self):
        clear_vite_manifest_cache()
        super().tearDown()

    @override_settings(DEBUG=False)
    def test_widget_init_does_not_require_vite_manifest(self):
        with TemporaryDirectory() as tmp_dir:
            with override_settings(STATIC_ROOT=tmp_dir):
                widget = MarkdownEditorWidget()

        self.assertEqual(widget.attrs["data-editor-target"], "content")
