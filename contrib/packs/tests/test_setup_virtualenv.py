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

import os
from pathlib import Path
from unittest import mock

import yaml

from pack_mgmt.setup_virtualenv import SetupVirtualEnvironmentAction
from st2tests.base import BaseActionTestCase


class SetupVirtualEnvironmentActionTestCase(BaseActionTestCase):
    action_cls = SetupVirtualEnvironmentAction

    def test_setup_virtualenv_defaults(self):
        self.assert_virtualenv_calls("setup_virtualenv", update=False, no_download=True)

    def test_setup_virtualenv_can_enable_downloads(self):
        self.assert_virtualenv_calls(
            "setup_virtualenv",
            update=False,
            no_download=False,
            overrides={"no_download": False},
        )

    def test_update_virtualenv_defaults(self):
        self.assert_virtualenv_calls("update_virtualenv", update=True, no_download=True)

    def assert_virtualenv_calls(self, name, update, no_download, overrides=None):
        path = Path(self._get_base_pack_path()) / "actions" / (name + ".yaml")
        metadata = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(metadata["entry_point"], "pack_mgmt/setup_virtualenv.py")
        parameters = metadata["parameters"]
        if name == "update_virtualenv":
            self.assertIs(parameters["update"]["immutable"], True)
        settings = {
            key: parameters[key]["default"]
            for key in ("update", "no_download")
            if key in parameters
        }
        settings.update(overrides or {})

        with mock.patch.dict(os.environ, {}, clear=True), mock.patch(
            "pack_mgmt.setup_virtualenv.setup_pack_virtualenv"
        ) as setup:
            action = self.get_action_instance()
            result = action.run(packs=["dependency", "application"], **settings)

        self.assertEqual(
            setup.call_args_list,
            [
                mock.call(
                    pack_name=pack,
                    update=update,
                    logger=action.logger,
                    proxy_config=None,
                    no_download=no_download,
                )
                for pack in ["dependency", "application"]
            ],
        )
        self.assertEqual(
            result,
            "Successfully set up virtualenv for the following packs: dependency, application",
        )
