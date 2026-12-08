# Copyright 2020 The StackStorm Authors.
# Copyright 2019 Extreme Networks, Inc.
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

from __future__ import absolute_import

import http.cookiejar
import json
import logging
from shlex import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


LOG = logging.getLogger(__name__)

# How many times a failed request is retried before the error is reported.
DEFAULT_HTTP_RETRIES = 3

# Seconds to wait while connecting to the StackStorm server. There is no default limit on
# waiting for the reply, because some API calls (e.g. installing a pack) are slow on purpose.
DEFAULT_HTTP_CONNECT_TIMEOUT = 10

# The first retry happens at once, then the waits double: 1s, 2s, 4s, ...
DEFAULT_HTTP_RETRY_BACKOFF_FACTOR = 0.5

# Never wait longer than this between retries, even if the server's Retry-After asks for more.
MAX_HTTP_RETRY_AFTER = 30

# Sending these again can't create anything twice on the server. POST and PATCH are left out:
# a POST that timed out may already have started an execution.
IDEMPOTENT_METHODS = frozenset(["DELETE", "GET", "HEAD", "OPTIONS", "PUT"])

# "Temporarily unavailable" answers from the server, or from a proxy in front of it.
RETRY_STATUS_CODES = frozenset([502, 503, 504])


class HTTPRetry(Retry):
    """
    urllib3 Retry which caps how long a Retry-After header can make the client wait.
    """

    def parse_retry_after(self, retry_after):
        return min(
            super(HTTPRetry, self).parse_retry_after(retry_after), MAX_HTTP_RETRY_AFTER
        )


def get_http_retry(retries, backoff_factor=None):
    """
    Return the retry rules used for every request made by HTTPClient.

    - Connection errors are retried for every method: the request never reached the server.
    - Read errors and 502 / 503 / 504 responses are only retried for idempotent methods.
    - Other errors (e.g. an invalid SSL certificate) are not retried, retrying wouldn't help.
    - When the retries run out on a bad status code, the last response is returned (not raised),
      so callers report the error exactly as they did before retries existed.

    :param retries: How many times to retry. 0 disables retrying.
    :type retries: ``int``

    :param backoff_factor: Defaults to DEFAULT_HTTP_RETRY_BACKOFF_FACTOR.
    :type backoff_factor: ``float``

    :rtype: :class:`urllib3.util.retry.Retry`
    """
    if backoff_factor is None:
        backoff_factor = DEFAULT_HTTP_RETRY_BACKOFF_FACTOR

    return HTTPRetry(
        total=retries,
        other=0,
        allowed_methods=IDEMPOTENT_METHODS,
        status_forcelist=RETRY_STATUS_CODES,
        backoff_factor=backoff_factor,
        respect_retry_after_header=True,
        raise_on_status=False,
    )


def add_ssl_verify_to_kwargs(func):
    def decorate(*args, **kwargs):
        if isinstance(args[0], HTTPClient) and "https" in getattr(args[0], "root", ""):
            cacert = getattr(args[0], "cacert", None)
            kwargs["verify"] = cacert if cacert is not None else False
        return func(*args, **kwargs)

    return decorate


def add_timeout_to_kwargs(func):
    """
    Add the HTTPClient's "timeout" to the kwargs passed to the requests method, unless the
    caller passed one.
    """

    def decorate(*args, **kwargs):
        if isinstance(args[0], HTTPClient):
            kwargs.setdefault("timeout", args[0].timeout)
        return func(*args, **kwargs)

    return decorate


def add_basic_auth_creds_to_kwargs(func):
    """
    Add "auth" tuple parameter to the kwargs object which is passed to requests method in case it's
    present on the HTTPClient object instance.
    """

    def decorate(*args, **kwargs):
        # NOTE: When logging in using /v1/auth/tokens API endpoint, "auth" argument will already be
        # present since basic authentication is used to authenticate against auth service to obtain
        # a token.
        #
        # In such scenarios, we don't pass additional basic auth headers to the server.
        #
        # This is not ideal, because it means if additional proxy based http auth is enabled, user
        # may be able to authenticate against StackStorm auth service and obtain a valid auth token
        # without using additional basic auth credentials, but all the request of the API operations
        # on StackStorm API won't work without additional basic auth credentials.
        if (
            "auth" not in kwargs
            and isinstance(args[0], HTTPClient)
            and getattr(args[0], "basic_auth", None)
        ):
            kwargs["auth"] = args[0].basic_auth
        return func(*args, **kwargs)

    return decorate


def add_auth_token_to_headers(func):
    def decorate(*args, **kwargs):
        headers = kwargs.get("headers", dict())

        token = kwargs.pop("token", None)
        if token:
            headers["X-Auth-Token"] = str(token)
            kwargs["headers"] = headers

        api_key = kwargs.pop("api_key", None)
        if api_key:
            headers["St2-Api-Key"] = str(api_key)
            kwargs["headers"] = headers

        return func(*args, **kwargs)

    return decorate


def add_json_content_type_to_headers(func):
    def decorate(*args, **kwargs):
        headers = kwargs.get("headers", dict())
        content_type = headers.get("content-type", "application/json")
        headers["content-type"] = content_type
        kwargs["headers"] = headers
        return func(*args, **kwargs)

    return decorate


def get_url_without_trailing_slash(value):
    """
    Function which strips a trailing slash from the provided url if one is present.

    :param value: URL to format.
    :type value: ``str``

    :rtype: ``str``
    """
    result = value[:-1] if value.endswith("/") else value
    return result


class HTTPClient(object):
    def __init__(
        self,
        root,
        cacert=None,
        debug=False,
        basic_auth=None,
        timeout=None,
        retries=None,
    ):
        """
        :param timeout: Seconds to wait for the server, both to connect and for each reply.
                        Defaults to DEFAULT_HTTP_CONNECT_TIMEOUT to connect and no limit on
                        the reply.
        :type timeout: ``float``

        :param retries: How many times a failed request is retried. Defaults to
                        DEFAULT_HTTP_RETRIES. 0 disables retrying.
        :type retries: ``int``
        """
        self.root = get_url_without_trailing_slash(root)
        self.cacert = cacert
        self.debug = debug
        self.basic_auth = basic_auth

        if timeout is None:
            # (connect timeout, read timeout)
            timeout = (DEFAULT_HTTP_CONNECT_TIMEOUT, None)
        self.timeout = timeout

        self.retries = retries if retries is not None else DEFAULT_HTTP_RETRIES
        self.session = self._get_session()

    def _get_session(self):
        session = requests.Session()

        # Keep requests independent of each other, as they were before a session was used:
        # don't store cookies the API sets (e.g. auth-token) and send them on later requests.
        session.cookies.set_policy(
            http.cookiejar.DefaultCookiePolicy(allowed_domains=[])
        )

        adapter = HTTPAdapter(max_retries=get_http_retry(self.retries))
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    @add_ssl_verify_to_kwargs
    @add_timeout_to_kwargs
    @add_auth_token_to_headers
    @add_basic_auth_creds_to_kwargs
    def get(self, url, **kwargs):
        response = self.session.get(self.root + url, **kwargs)
        response = self._response_hook(response=response)
        return response

    @add_ssl_verify_to_kwargs
    @add_timeout_to_kwargs
    @add_auth_token_to_headers
    @add_json_content_type_to_headers
    @add_basic_auth_creds_to_kwargs
    def post(self, url, data, **kwargs):
        response = self.session.post(self.root + url, json.dumps(data), **kwargs)
        response = self._response_hook(response=response)
        return response

    @add_ssl_verify_to_kwargs
    @add_timeout_to_kwargs
    @add_auth_token_to_headers
    @add_basic_auth_creds_to_kwargs
    def post_raw(self, url, data, **kwargs):
        response = self.session.post(self.root + url, data, **kwargs)
        response = self._response_hook(response=response)
        return response

    @add_ssl_verify_to_kwargs
    @add_timeout_to_kwargs
    @add_auth_token_to_headers
    @add_json_content_type_to_headers
    @add_basic_auth_creds_to_kwargs
    def put(self, url, data, **kwargs):
        response = self.session.put(self.root + url, json.dumps(data), **kwargs)
        response = self._response_hook(response=response)
        return response

    @add_ssl_verify_to_kwargs
    @add_timeout_to_kwargs
    @add_auth_token_to_headers
    @add_json_content_type_to_headers
    @add_basic_auth_creds_to_kwargs
    def patch(self, url, data, **kwargs):
        response = self.session.patch(self.root + url, data, **kwargs)
        response = self._response_hook(response=response)
        return response

    @add_ssl_verify_to_kwargs
    @add_timeout_to_kwargs
    @add_auth_token_to_headers
    @add_basic_auth_creds_to_kwargs
    def delete(self, url, **kwargs):
        response = self.session.delete(self.root + url, **kwargs)
        response = self._response_hook(response=response)
        return response

    def _response_hook(self, response):
        if self.debug:
            # Log cURL request line
            curl_line = self._get_curl_line_for_request(request=response.request)
            print("# -------- begin %d request ----------" % id(self))
            print(curl_line)
            print("# -------- begin %d response ----------" % (id(self)))
            print(response.text)
            print("# -------- end %d response ------------" % (id(self)))
            print("")

        return response

    def _get_curl_line_for_request(self, request):
        parts = ["curl"]

        # method
        method = request.method.upper()
        if method in ["HEAD"]:
            parts.extend(["--head"])
        else:
            parts.extend(["-X", quote(method)])

        # headers
        for key, value in request.headers.items():
            parts.extend(["-H ", quote("%s: %s" % (key, value))])

        # body
        if request.body:
            parts.extend(["--data-binary", quote(request.body)])

        # URL
        parts.extend([quote(request.url)])

        curl_line = " ".join(parts)
        return curl_line
