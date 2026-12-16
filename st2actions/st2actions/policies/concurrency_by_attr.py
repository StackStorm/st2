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

from st2common.constants import action as action_constants
from st2common import log as logging
from st2common.exceptions.db import StackStormDBObjectNotFoundError
from st2common.fields import JSONDictEscapedFieldCompatibilityField
from st2common.persistence import action as action_access
from st2common.services import action as action_service
from st2common.policies.concurrency import BaseConcurrencyApplicator
from st2common.services import coordination
from st2common.util import action_db as action_utils
from st2common.util import schema as schema_utils
from st2common.util.jinja import is_jinja_expression

__all__ = ["ConcurrencyByAttributeApplicator"]

LOG = logging.getLogger(__name__)


class ConcurrencyByAttributeApplicator(BaseConcurrencyApplicator):
    def __init__(
        self, policy_ref, policy_type, threshold=0, action="delay", attributes=None
    ):
        super(ConcurrencyByAttributeApplicator, self).__init__(
            policy_ref=policy_ref,
            policy_type=policy_type,
            threshold=threshold,
            action=action,
        )
        self.attributes = attributes or []

    def _get_policy_attributes(self, parameters):
        """Decode stored parameters and project only the policy attributes."""
        parameters = (
            JSONDictEscapedFieldCompatibilityField().parse_field_value(parameters) or {}
        )
        return {
            key: value for key, value in parameters.items() if key in self.attributes
        }

    def _get_static_defaults(self, action_ref):
        """Read literal defaults for policy attributes from action and runner metadata."""
        action = action_utils.get_action_by_ref(action_ref)
        if not action:
            return {}

        try:
            runner = action_utils.get_runnertype_by_name(action.runner_type["name"])
        except StackStormDBObjectNotFoundError:
            return {}

        schema = schema_utils.get_schema_for_action_parameters(action, runner)
        defaults = {}
        for key in self.attributes:
            parameter = schema.get("properties", {}).get(key, {})
            if "default" not in parameter:
                continue
            value = parameter["default"]
            # The runner can render templates using per-execution context, including
            # templates inside lists or dictionaries. Only compare literal defaults.
            if parameter.get("type") == "raw_string" or not is_jinja_expression(
                str(value)
            ):
                defaults[key] = value
        return defaults

    def _apply_before(self, target):

        scheduled_filters = {
            "status": action_constants.LIVEACTION_STATUS_SCHEDULED,
            "action": target.action,
        }
        scheduled = [i for i in action_access.LiveAction.query(**scheduled_filters)]

        running_filters = {
            "status": action_constants.LIVEACTION_STATUS_RUNNING,
            "action": target.action,
        }
        running = [i for i in action_access.LiveAction.query(**running_filters)]
        running.extend(scheduled)
        count = 0
        target_attributes = self._get_policy_attributes(target.parameters)
        defaults = None

        for peer in running:
            peer_attributes = self._get_policy_attributes(peer.parameters)
            if peer_attributes == target_attributes:
                count += 1
                continue

            # An unequal explicit value can never be made to match by a default.
            if any(
                peer_attributes[key] != target_attributes[key]
                for key in peer_attributes.keys() & target_attributes.keys()
            ):
                continue

            if defaults is None:
                defaults = self._get_static_defaults(target.action)
            if all(
                key in defaults
                and defaults[key]
                == target_attributes.get(key, peer_attributes.get(key))
                for key in peer_attributes.keys() ^ target_attributes.keys()
            ):
                count += 1

        # Mark the execution as scheduled if threshold is not reached or delayed otherwise.
        if count < self.threshold:
            LOG.debug(
                "There are %s instances of %s in scheduled or running status. "
                "Threshold of %s is not reached. Action execution will be scheduled.",
                count,
                target.action,
                self._policy_ref,
            )
            status = action_constants.LIVEACTION_STATUS_REQUESTED
        else:
            action = "delayed" if self.policy_action == "delay" else "canceled"
            LOG.debug(
                "There are %s instances of %s in scheduled or running status. "
                "Threshold of %s is reached. Action execution will be %s.",
                count,
                target.action,
                self._policy_ref,
                action,
            )
            status = self._get_status_for_policy_action(action=self.policy_action)

        # Update the status in the database. Publish status for cancellation so the
        # appropriate runner can cancel the execution. Other statuses are not published
        # because they will be picked up by the worker(s) to be processed again,
        # leading to duplicate action executions.
        publish = status == action_constants.LIVEACTION_STATUS_CANCELING
        target = action_service.update_status(target, status, publish=publish)

        return target

    def apply_before(self, target):
        target = super(ConcurrencyByAttributeApplicator, self).apply_before(
            target=target
        )

        valid_states = [
            action_constants.LIVEACTION_STATUS_REQUESTED,
            action_constants.LIVEACTION_STATUS_DELAYED,
        ]

        # Exit if target not in valid state.
        if target.status not in valid_states:
            LOG.debug(
                "The live action is not schedulable therefore the policy "
                '"%s" cannot be applied. %s',
                self._policy_ref,
                target,
            )
            return target

        # Warn users that the coordination service is not configured.
        if not coordination.configured():
            LOG.warning(
                "Coordination service is not configured. Policy enforcement is best effort."
            )

        target = self._apply_before(target)

        return target
