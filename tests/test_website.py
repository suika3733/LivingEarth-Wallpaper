import unittest
from unittest.mock import patch

from main import Api


class WebsiteTests(unittest.TestCase):
    @patch("main.os.startfile", create=True)
    def test_website_uses_default_browser_and_fixed_url(self, startfile):
        api = Api.__new__(Api)
        self.assertTrue(api.open_website()["ok"])
        startfile.assert_called_once_with("https://realearth.online/")
        with self.assertRaises(TypeError):
            api.open_website("https://example.org/")

    @patch("main.os.startfile", create=True, side_effect=OSError)
    def test_browser_unavailable(self, startfile):
        self.assertFalse(Api.__new__(Api).open_website()["ok"])
