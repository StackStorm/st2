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
from unittest import TestCase

from st2common.expressions.functions import time


class TestTimeJinjaFilters(TestCase):
    def test_to_human_time_from_seconds(self):
        self.assertEqual("0s", time.to_human_time_from_seconds(seconds=0))
        self.assertEqual("0.1\u03BCs", time.to_human_time_from_seconds(seconds=0.1))
        self.assertEqual("56s", time.to_human_time_from_seconds(seconds=56))
        self.assertEqual("56s", time.to_human_time_from_seconds(seconds=56.2))
        self.assertEqual("7m36s", time.to_human_time_from_seconds(seconds=456))
        self.assertEqual("1h16m0s", time.to_human_time_from_seconds(seconds=4560))
        self.assertEqual(
            "1y163d16h36m37s", time.to_human_time_from_seconds(seconds=45678997)
        )
        self.assertRaises(
            AssertionError, time.to_human_time_from_seconds, seconds="stuff"
        )

    def test_to_human_time_from_seconds_more_than_a_month(self):
        day = 24 * 60 * 60
        self.assertEqual("30d0h0m0s", time.to_human_time_from_seconds(seconds=30 * day))
        self.assertEqual("31d0h0m0s", time.to_human_time_from_seconds(seconds=31 * day))
        self.assertEqual("40d0h0m0s", time.to_human_time_from_seconds(seconds=40 * day))
        self.assertEqual(
            "100d1h0m5s",
            time.to_human_time_from_seconds(seconds=100 * day + 3605),
        )
        self.assertEqual(
            "364d23h59m59s", time.to_human_time_from_seconds(seconds=365 * day - 1)
        )
        self.assertEqual(
            "1y0d0h0m0s", time.to_human_time_from_seconds(seconds=365 * day)
        )
        self.assertEqual(
            "3y59d0h0m0s",
            time.to_human_time_from_seconds(seconds=(3 * 365 + 59) * day),
        )
        self.assertEqual(
            "40d0h0m0s", time.to_human_time_from_seconds(seconds=40 * day + 0.4)
        )
