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

import os
import logging
import warnings

import six

from st2client import models
from st2client.utils import httpclient
from st2client.models.core import ResourceManager
from st2client.models.core import ActionAliasResourceManager
from st2client.models.core import ActionAliasExecutionManager
from st2client.models.core import ActionResourceManager
from st2client.models.core import ExecutionResourceManager
from st2client.models.core import InquiryResourceManager
from st2client.models.core import TriggerInstanceResourceManager
from st2client.models.core import PackResourceManager
from st2client.models.core import ConfigManager
from st2client.models.core import WebhookManager
from st2client.models.core import StreamManager
from st2client.models.core import WorkflowManager
from st2client.models.core import ServiceRegistryGroupsManager
from st2client.models.core import ServiceRegistryMembersManager
from st2client.models.core import add_auth_token_to_kwargs_from_env
from st2client.models.core import KeyValuePairResourceManager


LOG = logging.getLogger(__name__)

# Default values for the options not explicitly specified by the user
DEFAULT_API_PORT = 9101
DEFAULT_AUTH_PORT = 9100
DEFAULT_STREAM_PORT = 9102

DEFAULT_BASE_URL = "http://127.0.0.1"
DEFAULT_API_VERSION = "v1"


def get_http_timeout(value):
    """
    Validate the HTTP timeout given as an argument, an environment variable or a config option.

    :rtype: ``float`` or ``None`` when no timeout was given.
    """
    if value is None or value == "":
        return None

    try:
        timeout = float(value)
    except (TypeError, ValueError):
        timeout = None

    if timeout is None or not timeout > 0:
        raise ValueError(
            'HTTP timeout needs to be a number of seconds greater than 0, got "%s"'
            % (value)
        )

    return timeout


def get_http_retries(value):
    """
    Validate the number of HTTP retries given as an argument, an environment variable or a
    config option.

    :rtype: ``int`` or ``None`` when no number of retries was given.
    """
    if value is None or value == "":
        return None

    try:
        retries = int(value)
    except (TypeError, ValueError):
        retries = None

    if retries is None or retries < 0:
        raise ValueError(
            'HTTP retries needs to be a whole number, 0 or greater, got "%s"' % (value)
        )

    return retries


class Client(object):
    def __init__(
        self,
        base_url=None,
        auth_url=None,
        api_url=None,
        stream_url=None,
        api_version=None,
        cacert=None,
        debug=False,
        token=None,
        api_key=None,
        basic_auth=None,
        timeout=None,
        retries=None,
    ):
        # Get CLI options. If not given, then try to get it from the environment.
        self.endpoints = dict()

        # Populate the endpoints
        if base_url:
            self.endpoints["base"] = base_url
        else:
            self.endpoints["base"] = os.environ.get("ST2_BASE_URL", DEFAULT_BASE_URL)

        api_version = api_version or os.environ.get(
            "ST2_API_VERSION", DEFAULT_API_VERSION
        )

        self.endpoints["exp"] = "%s:%s/%s" % (
            self.endpoints["base"],
            DEFAULT_API_PORT,
            "exp",
        )

        if api_url:
            self.endpoints["api"] = api_url
        else:
            self.endpoints["api"] = os.environ.get(
                "ST2_API_URL",
                "%s:%s/%s" % (self.endpoints["base"], DEFAULT_API_PORT, api_version),
            )

        if auth_url:
            self.endpoints["auth"] = auth_url
        else:
            self.endpoints["auth"] = os.environ.get(
                "ST2_AUTH_URL", "%s:%s" % (self.endpoints["base"], DEFAULT_AUTH_PORT)
            )

        if stream_url:
            self.endpoints["stream"] = stream_url
        else:
            self.endpoints["stream"] = os.environ.get(
                "ST2_STREAM_URL",
                "%s:%s/%s" % (self.endpoints["base"], DEFAULT_STREAM_PORT, api_version),
            )

        if cacert is not None:
            self.cacert = cacert
        else:
            self.cacert = os.environ.get("ST2_CACERT", None)

        # Note: boolean is also a valid value for "cacert"
        is_cacert_string = isinstance(self.cacert, six.string_types)
        if self.cacert and is_cacert_string and not os.path.isfile(self.cacert):
            raise ValueError('CA cert file "%s" does not exist.' % (self.cacert))

        self.debug = debug

        # Note: This is a nasty hack for now, but we need to get rid of the decrator abuse
        if token:
            os.environ["ST2_AUTH_TOKEN"] = token

        self.token = token

        if api_key:
            os.environ["ST2_API_KEY"] = api_key

        self.api_key = api_key

        if basic_auth:
            # NOTE: We assume username can't contain colons
            if len(basic_auth.split(":", 1)) != 2:
                raise ValueError(
                    "basic_auth config options needs to be in the "
                    "username:password notation"
                )

            self.basic_auth = tuple(basic_auth.split(":", 1))
        else:
            self.basic_auth = None

        # Timeout and retries used for every HTTP request to the StackStorm API. When not given,
        # httpclient.HTTPClient defaults are used.
        if timeout is None:
            timeout = os.environ.get("ST2_HTTP_TIMEOUT", None)
        self.timeout = get_http_timeout(timeout)

        if retries is None:
            retries = os.environ.get("ST2_HTTP_RETRIES", None)
        self.retries = get_http_retries(retries)

        # Instantiate resource managers and assign appropriate API endpoint.
        self.managers = dict()
        self.managers["Token"] = ResourceManager(
            models.Token,
            self.endpoints["auth"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["RunnerType"] = ResourceManager(
            models.RunnerType,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Action"] = ActionResourceManager(
            models.Action,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["ActionAlias"] = ActionAliasResourceManager(
            models.ActionAlias,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["ActionAliasExecution"] = ActionAliasExecutionManager(
            models.ActionAliasExecution,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["ApiKey"] = ResourceManager(
            models.ApiKey,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Config"] = ConfigManager(
            models.Config,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["ConfigSchema"] = ResourceManager(
            models.ConfigSchema,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Execution"] = ExecutionResourceManager(
            models.Execution,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        # NOTE: LiveAction has been deprecated in favor of Execution. It will be left here for
        # backward compatibility reasons until v3.2.0
        self.managers["LiveAction"] = self.managers["Execution"]
        self.managers["Inquiry"] = InquiryResourceManager(
            models.Inquiry,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Pack"] = PackResourceManager(
            models.Pack,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Policy"] = ResourceManager(
            models.Policy,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["PolicyType"] = ResourceManager(
            models.PolicyType,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Rule"] = ResourceManager(
            models.Rule,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Sensor"] = ResourceManager(
            models.Sensor,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["TriggerType"] = ResourceManager(
            models.TriggerType,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Trigger"] = ResourceManager(
            models.Trigger,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["TriggerInstance"] = TriggerInstanceResourceManager(
            models.TriggerInstance,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["KeyValuePair"] = KeyValuePairResourceManager(
            models.KeyValuePair,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Webhook"] = WebhookManager(
            models.Webhook,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Timer"] = ResourceManager(
            models.Timer,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Trace"] = ResourceManager(
            models.Trace,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["RuleEnforcement"] = ResourceManager(
            models.RuleEnforcement,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Stream"] = StreamManager(
            self.endpoints["stream"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["Workflow"] = WorkflowManager(
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )

        # Service Registry
        self.managers["ServiceRegistryGroups"] = ServiceRegistryGroupsManager(
            models.ServiceRegistryGroup,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )

        self.managers["ServiceRegistryMembers"] = ServiceRegistryMembersManager(
            models.ServiceRegistryMember,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )

        # RBAC
        self.managers["Role"] = ResourceManager(
            models.Role,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        self.managers["UserRoleAssignment"] = ResourceManager(
            models.UserRoleAssignment,
            self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )

    @add_auth_token_to_kwargs_from_env
    def get_user_info(self, **kwargs):
        """
        Retrieve information about the current user which is authenticated against StackStorm API.

        :rtype: ``dict``
        """
        url = "/user"
        client = httpclient.HTTPClient(
            root=self.endpoints["api"],
            cacert=self.cacert,
            debug=self.debug,
            basic_auth=self.basic_auth,
            timeout=self.timeout,
            retries=self.retries,
        )
        response = client.get(url=url, **kwargs)

        if response.status_code != 200:
            ResourceManager.handle_error(response)

        return response.json()

    @property
    def actions(self):
        return self.managers["Action"]

    @property
    def apikeys(self):
        return self.managers["ApiKey"]

    @property
    def keys(self):
        return self.managers["KeyValuePair"]

    @property
    def executions(self):
        return self.managers["Execution"]

    # NOTE: LiveAction has been deprecated in favor of Execution. It will be left here for
    # backward compatibility reasons until v3.2.0
    @property
    def liveactions(self):
        warnings.warn(
            (
                "st2client.liveactions has been renamed to st2client.executions, please "
                "update your code"
            ),
            DeprecationWarning,
        )
        return self.executions

    @property
    def inquiries(self):
        return self.managers["Inquiry"]

    @property
    def packs(self):
        return self.managers["Pack"]

    @property
    def policies(self):
        return self.managers["Policy"]

    @property
    def policytypes(self):
        return self.managers["PolicyType"]

    @property
    def rules(self):
        return self.managers["Rule"]

    @property
    def runners(self):
        return self.managers["RunnerType"]

    @property
    def sensors(self):
        return self.managers["Sensor"]

    @property
    def tokens(self):
        return self.managers["Token"]

    @property
    def triggertypes(self):
        return self.managers["TriggerType"]

    @property
    def triggerinstances(self):
        return self.managers["TriggerInstance"]

    @property
    def trace(self):
        return self.managers["Trace"]

    @property
    def ruleenforcements(self):
        return self.managers["RuleEnforcement"]

    @property
    def webhooks(self):
        return self.managers["Webhook"]

    @property
    def workflows(self):
        return self.managers["Workflow"]
