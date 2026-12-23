"""Transport regression tests: run with python -m unittest discover -s scraper."""
import http.client
import unittest
import urllib.error
from unittest.mock import patch, MagicMock

import build


@patch("build.time.sleep")
@patch("build.urllib.request.urlopen")
class FetchTests(unittest.TestCase):
    url = "https://example.invalid/status"

    def test_disconnect_then_recovery(self, request, sleep):
        reply = MagicMock()
        reply.__enter__.return_value = reply
        reply.headers.get_content_charset.return_value = "utf-8"
        reply.read.return_value = b"OK"
        request.side_effect = [http.client.RemoteDisconnected(), reply]
        self.assertEqual(build.fetch(self.url), "OK")
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(3)

    def test_disconnect_stays_local_to_source(self, request, sleep):
        request.side_effect = http.client.RemoteDisconnected("no response")
        with self.assertRaises(urllib.error.URLError) as caught:
            build.fetch(self.url)
        self.assertIsInstance(caught.exception.reason, http.client.RemoteDisconnected)
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(3)

    def test_interrupted_read(self, request, sleep):
        request.return_value.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b"half")
        with self.assertRaises(urllib.error.URLError):
            build.fetch(self.url)
        self.assertEqual(request.call_count, 2)

    def test_programming_errors_are_not_hidden(self, request, sleep):
        request.side_effect = TypeError("bug")
        with self.assertRaises(TypeError):
            build.fetch(self.url)
        sleep.assert_not_called()
