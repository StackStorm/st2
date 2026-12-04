# Copyright 2020-2026 The StackStorm Authors.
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
Tests for the wsgi_server() compatibility wrapper, which has to work with whichever
concurrency library is configured, with and without TLS.
"""

import http.client
import os
import socket
import ssl
import unittest

from st2common.util import concurrency
from st2tests.fixtures.ssl_certs.fixture import FIXTURE_PATH as CERTS_FIXTURES_PATH

CERT_FILE = os.path.join(CERTS_FIXTURES_PATH, "server", "server_certificate.pem")
KEY_FILE = os.path.join(CERTS_FIXTURES_PATH, "server", "private_key.pem")
CA_FILE = os.path.join(CERTS_FIXTURES_PATH, "ca", "ca_certificate_bundle.pem")
# The fixture server certificate is issued by the fixture CA to CN=localhost (no SAN)
SERVER_HOSTNAME = "localhost"


def app(environ, start_response):
    # Anything which needs to switch to the event loop fails if the request is being handled in
    # the gevent hub greenlet itself (e.g. a DNS lookup when the DB layer opens a new connection)
    concurrency.sleep(0.01)
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"ok"]


class WSGIServerTestCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.sock = concurrency.listen_server("127.0.0.1", 0)
        self.port = self.sock.getsockname()[1]
        self.server = None

    def tearDown(self):
        if self.server:
            concurrency.kill(self.server)
        self.sock.close()
        super().tearDown()

    def _start(self, **kwargs):
        self.server = concurrency.spawn(
            concurrency.wsgi_server, self.sock, app, log_output=False, **kwargs
        )
        concurrency.sleep(0.1)

    def _get(self, https, cafile=CA_FILE, server_hostname=SERVER_HOSTNAME):
        """
        Make a GET request. HTTPS connections verify the server certificate against ``cafile``
        (or only the system trust store if it is None) and check it was issued for
        ``server_hostname``. The connection itself always goes to the loopback address.
        """
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        if https:
            context = ssl.create_default_context(cafile=cafile)
            # The fixture certificate only has a common name, no subjectAltName
            context.hostname_checks_common_name = True
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            try:
                conn.sock = context.wrap_socket(sock, server_hostname=server_hostname)
            except BaseException:
                sock.close()
                raise
        try:
            conn.request("GET", "/")
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_http(self):
        self._start()
        self.assertEqual(self._get(https=False), (200, b"ok"))

    def test_http_custom_pool(self):
        pool = concurrency.get_green_pool_class()(10)
        self._start(custom_pool=pool)
        self.assertEqual(self._get(https=False), (200, b"ok"))

    def test_https(self):
        # The listening socket is a plain socket, the server does the TLS handshake. The client
        # verifies the certificate chain against the fixture CA and the host name.
        self._start(certfile=CERT_FILE, keyfile=KEY_FILE)
        self.assertEqual(self._get(https=True), (200, b"ok"))

    def test_https_untrusted_ca(self):
        # Without the fixture CA the certificate must not be trusted
        self._start(certfile=CERT_FILE, keyfile=KEY_FILE)
        with self.assertRaises(ssl.SSLCertVerificationError):
            self._get(https=True, cafile=None)
        # a client which refused the certificate must not take the server down
        self.assertEqual(self._get(https=True), (200, b"ok"))

    def test_https_wrong_hostname(self):
        # The CA is trusted but the certificate was not issued for this host name
        self._start(certfile=CERT_FILE, keyfile=KEY_FILE)
        with self.assertRaises(ssl.SSLCertVerificationError):
            self._get(https=True, server_hostname="st2auth.example.com")
        self.assertEqual(self._get(https=True), (200, b"ok"))

    def test_https_rejects_plain_http(self):
        self._start(certfile=CERT_FILE, keyfile=KEY_FILE)
        with self.assertRaises((http.client.HTTPException, OSError)):
            self._get(https=False)
        # a client speaking the wrong protocol must not take the server down
        self.assertEqual(self._get(https=True), (200, b"ok"))
