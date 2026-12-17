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

from types import SimpleNamespace
from unittest import mock

from pack_mgmt.register import St2RegisterAction
from st2tests.base import BaseActionTestCase


class RegisterActionTestCase(BaseActionTestCase):
    action_cls = St2RegisterAction

    def setUp(self):
        super().setUp()
        self.request = mock.Mock()
        self.response = mock.Mock()
        self.response.to_dict.return_value = {"registered": 2}

        def register(**kwargs):
            self.request(**kwargs)
            return self.response

        client = SimpleNamespace(packs=SimpleNamespace(register=register))
        with mock.patch.object(self.action_cls, "_get_client", return_value=client):
            self.action = self.get_action_instance()

    def test_registers_dependencies_first_and_converts_result(self):
        result = self.action.run(
            register="actions,rules,trigger", packs=["application", "dependency"]
        )

        self.request.assert_called_once_with(
            types=["action", "rule", "trigger"], packs=["dependency", "application"]
        )
        self.response.to_dict.assert_called_once_with()
        self.assertEqual(result, {"registered": 2})

    def test_registers_all_types_without_a_pack_filter(self):
        self.action.run(register="all", packs=[])

        self.request.assert_called_once_with(types=["all"])
