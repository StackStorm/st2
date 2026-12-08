# Copyright 2026 The StackStorm Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
Tests for the timeout and retry behaviour of st2client's HTTP client.

The retry tests talk to a real (tiny) HTTP server running in a thread, so they check what
actually goes over the wire: how many requests the server received.
"""

from __future__ import absolute_import

import os
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer

import mock
import requests
from urllib3.util.retry import Retry

from st2client import shell
from st2client.client import Client
from st2client.utils import httpclient
from st2client.utils.httpclient import HTTPClient
from st2client.utils.httpclient import HTTPRetry


class ScriptedRequestHandler(BaseHTTPRequestHandler):
    """
    Answers with the next status code from the server's script (200 when it runs out) and
    counts the requests it receives.
    """

    def _handle(self):
        server = self.server
        server.hits += 1
        server.cookies.append(self.headers.get("Cookie"))

        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)

        if server.delay:
            time.sleep(server.delay)

        status = server.statuses.pop(0) if server.statuses else 200
        body = b"{}"
        self.send_response(status)
        for name, value in server.response_headers.items():
            self.send_header(name, value)
        self.send_header("Set-Cookie", "auth-token=secret")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()

        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # The client gave up waiting (read timeout tests)
            pass

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

    def log_message(self, *args):
        pass


class HTTPClientRetryTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedRequestHandler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = "http://127.0.0.1:%s" % (cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        super(HTTPClientRetryTestCase, self).setUp()

        # Retry immediately, so the tests don't sleep
        patcher = mock.patch.object(httpclient, "DEFAULT_HTTP_RETRY_BACKOFF_FACTOR", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.script()

    def script(self, statuses=None, delay=0, headers=None):
        self.server.statuses = list(statuses or [])
        self.server.delay = delay
        self.server.response_headers = headers or {}
        self.server.hits = 0
        self.server.cookies = []

    def test_get_is_retried_until_it_succeeds(self):
        self.script(statuses=[503, 503])

        response = HTTPClient(self.url).get("/v1/actions")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.server.hits, 3)

    def test_idempotent_methods_are_retried_on_502_503_504(self):
        client = HTTPClient(self.url)
        calls = [
            ("GET", lambda: client.get("/v1/actions")),
            ("PUT", lambda: client.put("/v1/actions/1", {})),
            ("DELETE", lambda: client.delete("/v1/actions/1")),
        ]

        for status in [502, 503, 504]:
            for method, call in calls:
                self.script(statuses=[status])
                response = call()
                self.assertEqual(response.status_code, 200, (method, status))
                self.assertEqual(self.server.hits, 2, (method, status))

    def test_last_response_is_returned_when_retries_run_out(self):
        self.script(statuses=[503] * 10)

        response = HTTPClient(self.url).get("/v1/actions")

        # Callers handle the error response exactly as they did before retries existed
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.server.hits, 1 + httpclient.DEFAULT_HTTP_RETRIES)

    def test_post_and_patch_are_never_sent_twice(self):
        client = HTTPClient(self.url)
        calls = [
            ("POST", lambda: client.post("/v1/executions", {})),
            ("POST raw", lambda: client.post_raw("/v1/executions", "{}")),
            ("PATCH", lambda: client.patch("/v1/executions/1", "{}")),
        ]

        for method, call in calls:
            self.script(statuses=[503, 503])
            response = call()
            self.assertEqual(response.status_code, 503, method)
            self.assertEqual(self.server.hits, 1, method)

    def test_other_error_status_codes_are_not_retried(self):
        client = HTTPClient(self.url)

        for status in [400, 401, 404, 500]:
            self.script(statuses=[status])
            response = client.get("/v1/actions")
            self.assertEqual(response.status_code, status)
            self.assertEqual(self.server.hits, 1, status)

    def test_custom_number_of_retries(self):
        self.script(statuses=[503] * 10)

        response = HTTPClient(self.url, retries=1).get("/v1/actions")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.server.hits, 2)

    def test_zero_retries_disables_retrying(self):
        self.script(statuses=[503])

        response = HTTPClient(self.url, retries=0).get("/v1/actions")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.server.hits, 1)

    def test_read_timeout_is_retried_for_get(self):
        self.script(delay=0.5)

        client = HTTPClient(self.url, timeout=0.1, retries=1)
        self.assertRaises(
            requests.exceptions.ConnectionError, client.get, "/v1/actions"
        )
        self.assertEqual(self.server.hits, 2)

    def test_read_timeout_is_not_retried_for_post(self):
        self.script(delay=0.5)

        client = HTTPClient(self.url, timeout=0.1)
        self.assertRaises(
            requests.exceptions.ReadTimeout, client.post, "/v1/executions", {}
        )
        self.assertEqual(self.server.hits, 1)

    def test_retry_after_header_is_respected_but_capped(self):
        self.script(statuses=[503], headers={"Retry-After": "3600"})

        with mock.patch.object(httpclient, "MAX_HTTP_RETRY_AFTER", 0.2):
            start = time.time()
            response = HTTPClient(self.url).get("/v1/actions")
            elapsed = time.time() - start

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.server.hits, 2)
        self.assertGreaterEqual(elapsed, 0.2)
        self.assertLess(elapsed, 5)

    def test_cookies_set_by_the_api_are_not_sent_back(self):
        client = HTTPClient(self.url)

        client.get("/v1/actions")
        client.get("/v1/actions")

        self.assertEqual(self.server.cookies, [None, None])


class HTTPClientConnectionErrorTestCase(unittest.TestCase):
    def setUp(self):
        super(HTTPClientConnectionErrorTestCase, self).setUp()

        patcher = mock.patch.object(httpclient, "DEFAULT_HTTP_RETRY_BACKOFF_FACTOR", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

        # A port nothing listens on
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.url = "http://127.0.0.1:%s" % (sock.getsockname()[1])
        sock.close()

    def test_connection_errors_are_retried_for_every_method(self):
        # The request never reached the server, so sending it again is safe, even for POST
        client = HTTPClient(self.url)
        calls = [
            ("GET", lambda: client.get("/v1/actions")),
            ("POST", lambda: client.post("/v1/executions", {})),
        ]

        for method, call in calls:
            with mock.patch.object(
                HTTPRetry, "increment", autospec=True, side_effect=Retry.increment
            ) as increment:
                self.assertRaises(requests.exceptions.ConnectionError, call)

            self.assertEqual(
                increment.call_count, 1 + httpclient.DEFAULT_HTTP_RETRIES, method
            )


class HTTPClientOptionsTestCase(unittest.TestCase):
    def test_default_timeout_limits_connecting_only(self):
        client = HTTPClient("http://127.0.0.1:9101")

        self.assertEqual(
            client.timeout, (httpclient.DEFAULT_HTTP_CONNECT_TIMEOUT, None)
        )
        self.assertEqual(client.retries, httpclient.DEFAULT_HTTP_RETRIES)

    @mock.patch.object(requests.Session, "get")
    def test_timeout_is_passed_to_requests(self, mock_get):
        HTTPClient("http://127.0.0.1:9101", timeout=5).get("/v1/actions")

        mock_get.assert_called_with("http://127.0.0.1:9101/v1/actions", timeout=5)

    @mock.patch.object(requests.Session, "get")
    def test_timeout_given_by_the_caller_wins(self, mock_get):
        HTTPClient("http://127.0.0.1:9101", timeout=5).get("/v1/actions", timeout=60)

        mock_get.assert_called_with("http://127.0.0.1:9101/v1/actions", timeout=60)

    def test_retry_after_is_capped(self):
        retry = HTTPRetry()

        self.assertEqual(
            retry.parse_retry_after("3600"), httpclient.MAX_HTTP_RETRY_AFTER
        )
        self.assertEqual(retry.parse_retry_after("2"), 2)

    def test_retry_rules(self):
        retry = httpclient.get_http_retry(3)

        self.assertEqual(retry.total, 3)
        self.assertEqual(retry.other, 0)
        self.assertFalse(retry.raise_on_status)
        self.assertNotIn("POST", retry.allowed_methods)
        self.assertNotIn("PATCH", retry.allowed_methods)
        self.assertEqual(set(retry.status_forcelist), {502, 503, 504})


class ClientHTTPOptionsTestCase(unittest.TestCase):
    def setUp(self):
        super(ClientHTTPOptionsTestCase, self).setUp()

        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ["ST2_HTTP_TIMEOUT", "ST2_HTTP_RETRIES"]:
            os.environ.pop(name, None)

    def assertHTTPOptions(self, client, timeout, retries):
        self.assertEqual(client.timeout, timeout)
        self.assertEqual(client.retries, retries)

        # Every manager's HTTP client gets the same options
        for name, manager in client.managers.items():
            if timeout is None:
                expected_timeout = (httpclient.DEFAULT_HTTP_CONNECT_TIMEOUT, None)
            else:
                expected_timeout = timeout
            if retries is None:
                expected_retries = httpclient.DEFAULT_HTTP_RETRIES
            else:
                expected_retries = retries

            self.assertEqual(manager.client.timeout, expected_timeout, name)
            self.assertEqual(manager.client.retries, expected_retries, name)

    def test_defaults(self):
        self.assertHTTPOptions(Client(), timeout=None, retries=None)

    def test_arguments(self):
        self.assertHTTPOptions(Client(timeout=5, retries=1), timeout=5.0, retries=1)

    def test_environment_variables(self):
        os.environ["ST2_HTTP_TIMEOUT"] = "7.5"
        os.environ["ST2_HTTP_RETRIES"] = "0"

        self.assertHTTPOptions(Client(), timeout=7.5, retries=0)

    def test_arguments_win_over_environment_variables(self):
        os.environ["ST2_HTTP_TIMEOUT"] = "7.5"
        os.environ["ST2_HTTP_RETRIES"] = "0"

        self.assertHTTPOptions(Client(timeout=5, retries=1), timeout=5.0, retries=1)

    def test_invalid_values_are_rejected(self):
        for timeout in [0, -1, "abc", "nan"]:
            self.assertRaisesRegex(ValueError, "HTTP timeout", Client, timeout=timeout)

        for retries in [-1, "abc", "1.5"]:
            self.assertRaisesRegex(ValueError, "HTTP retries", Client, retries=retries)

        os.environ["ST2_HTTP_RETRIES"] = "two"
        self.assertRaisesRegex(ValueError, "HTTP retries", Client)


class ShellHTTPOptionsTestCase(unittest.TestCase):
    def setUp(self):
        super(ShellHTTPOptionsTestCase, self).setUp()

        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ["ST2_HTTP_TIMEOUT", "ST2_HTTP_RETRIES", "ST2_CLI_SKIP_CONFIG"]:
            os.environ.pop(name, None)

        self.shell = shell.Shell()

        config_fd, self.config_path = tempfile.mkstemp(suffix=".ini")
        with os.fdopen(config_fd, "w") as config_file:
            config_file.write("[general]\nhttp_timeout = 30.5\nhttp_retries = 5\n")
        self.addCleanup(os.unlink, self.config_path)

    def get_client(self, args):
        parsed_args = self.shell.parser.parse_args(args + ["action", "list"])
        return self.shell.get_client(parsed_args)

    def test_cli_arguments(self):
        client = self.get_client(
            ["--skip-config", "--http-timeout", "2.5", "--http-retries", "0"]
        )

        self.assertEqual(client.timeout, 2.5)
        self.assertEqual(client.retries, 0)

    def test_config_file(self):
        client = self.get_client(["--config-file", self.config_path])

        self.assertEqual(client.timeout, 30.5)
        self.assertEqual(client.retries, 5)

    def test_cli_arguments_win_over_config_file(self):
        client = self.get_client(
            ["--config-file", self.config_path, "--http-retries", "1"]
        )

        self.assertEqual(client.timeout, 30.5)
        self.assertEqual(client.retries, 1)
