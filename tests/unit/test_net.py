import io
import socket
import ssl
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from charmer import net
from charmer.util import CharmerError

URL = "https://example.test/models"


class NetTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(net, "context", return_value=None))
        self.open = self.enterContext(patch.object(urllib.request, "build_opener")).return_value.open

    def test_http_error_carries_status_without_response_text(self):
        self.open.side_effect = urllib.error.HTTPError(URL, 401, "private", {}, io.BytesIO(b"private"))
        with self.assertRaises(CharmerError) as caught:
            net.get(URL)
        error = caught.exception
        self.assertEqual(error.status, 401)
        self.assertEqual(error.message, "the server returned HTTP 401")
        self.assertEqual(error.fix, "check the server address and access")

    def test_transfer_failure_gives_a_clean_reason(self):
        for reason, detail in (
            (socket.gaierror(-2, "host\nnot found\033."), "host not found"),
            (ssl.SSLCertVerificationError(1, "certificate has expired"), "certificate has expired"),
            (TimeoutError(), "connection timed out"),
            (ConnectionRefusedError(), "connection refused"),
            (ConnectionRefusedError(111, "server refused the connection"), "server refused the connection"),
        ):
            with self.subTest(reason=reason):
                self.open.side_effect = urllib.error.URLError(reason)
                with self.assertRaises(CharmerError) as caught:
                    net.get(URL)
                error = caught.exception
                self.assertIsNone(error.status)
                self.assertTrue(error.message.startswith("the transfer failed: "))
                self.assertTrue(error.message.endswith(detail), error.message)
                self.assertEqual(error.fix, "check the connection and try again")

    def test_request_errors_never_echo_header_values(self):
        self.open.side_effect = ValueError("invalid header value: private")
        with self.assertRaises(CharmerError) as caught:
            net.get(URL)
        self.assertNotIn("private", caught.exception.message)

    def test_download_errors_give_a_short_next_step(self):
        dest = Path(self.enterContext(tempfile.TemporaryDirectory())) / "out"
        with self.assertRaises(CharmerError) as caught:
            net.download("http://example.test/file", dest, 1, "unused")
        self.assertEqual(caught.exception.message, "downloads require HTTPS")
        self.assertEqual(caught.exception.fix, "check the download address")
        self.open.return_value = io.BytesIO(b"x")
        with self.assertRaises(CharmerError) as caught:
            net.download(URL, dest, 1, "wrong")
        self.assertEqual(caught.exception.message, "the file does not match its expected size or checksum")
        self.assertEqual(caught.exception.fix, "get a fresh copy and retry")

    def test_blocked_redirects_and_oversized_responses(self):
        with self.assertRaises(CharmerError) as caught:
            net.Redirects(()).redirect_request(urllib.request.Request(URL), None, 302, "", {}, "https://other.test")
        self.assertEqual(caught.exception.status, 302)
        self.assertEqual(caught.exception.message, "the server redirected the request")
        self.open.return_value = io.BytesIO(b"too long")
        with self.assertRaises(CharmerError) as caught:
            net.get(URL, limit=1)
        self.assertIsNone(caught.exception.status)
        self.assertEqual(caught.exception.message, "the response is too large")
