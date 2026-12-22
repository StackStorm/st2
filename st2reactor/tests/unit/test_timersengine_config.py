# Copyright 2020 The StackStorm Authors.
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

from unittest import mock

import pytest
from oslo_config import cfg

from st2common.constants.timer import TIMER_DISABLED_LOG_LINE, TIMER_ENABLED_LOG_LINE
from st2reactor.cmd import timersengine
from st2reactor.timer import config


@pytest.fixture
def parse_config(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "CONF", cfg.ConfigOpts())
    config.register_opts()

    def parse(contents):
        config_path = tmp_path / "st2.conf"
        config_path.write_text(contents)
        config.parse_args(["--config-file", str(config_path)])

    return parse


def test_timer_starts_with_default_config(parse_config):
    parse_config("")

    with (
        mock.patch.object(timersengine, "St2Timer") as timer,
        mock.patch.object(timersengine.concurrency, "spawn") as spawn,
        mock.patch.object(timersengine.concurrency, "wait", return_value=0) as wait,
        mock.patch.object(timersengine.LOG, "info") as log,
    ):
        assert timersengine._run_worker() == 0

    timer.assert_called_once_with(local_timezone="America/Los_Angeles")
    spawn.assert_called_once_with(timersengine._kickoff_timer, timer.return_value)
    wait.assert_called_once_with(spawn.return_value)
    timer.return_value.cleanup.assert_called_once_with()
    log.assert_any_call(TIMER_ENABLED_LOG_LINE)
    assert config.get_logging_config_path() == "/etc/st2/logging.timersengine.conf"


def test_timersengine_disable_overrides_legacy_config(parse_config):
    parse_config("[timersengine]\nenable = False\n[timer]\nenable = True\n")

    with (
        mock.patch.object(timersengine, "St2Timer") as timer,
        mock.patch.object(timersengine.LOG, "info") as log,
    ):
        assert timersengine._run_worker() == 0

    timer.assert_not_called()
    log.assert_any_call(TIMER_DISABLED_LOG_LINE)


def test_timersengine_ignores_legacy_config(parse_config):
    parse_config(
        "[timersengine]\n"
        "local_timezone = Europe/Paris\n"
        "logging = /etc/st2/custom-timersengine.conf\n"
        "[timer]\n"
        "local_timezone = UTC\n"
        "logging = /etc/st2/legacy-timer.conf\n"
    )

    with (
        mock.patch.object(timersengine, "St2Timer") as timer,
        mock.patch.object(timersengine.concurrency, "spawn"),
        mock.patch.object(timersengine.concurrency, "wait", return_value=0),
    ):
        assert timersengine._run_worker() == 0

    timer.assert_called_once_with(local_timezone="Europe/Paris")
    assert config.get_logging_config_path() == "/etc/st2/custom-timersengine.conf"
    assert "timer" not in cfg.CONF
