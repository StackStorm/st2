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

import unittest

from st2common.exceptions.apivalidation import ValueValidationException
from st2common.validators.api.reactor import validate_criteria


class RuleCriteriaValidationTestCase(unittest.TestCase):
    def test_existence_operators_accept_omitted_pattern(self):
        """Allow rules to check for field presence without a pattern."""
        for operator in ("exists", "nexists"):
            with self.subTest(operator=operator):
                validate_criteria({"trigger.org_id": {"type": operator}})

    def test_existence_operators_accept_null_pattern(self):
        """Allow a null pattern for operators that do not use it."""
        for operator in ("exists", "nexists"):
            with self.subTest(operator=operator):
                validate_criteria(
                    {"trigger.org_id": {"type": operator, "pattern": None}}
                )

    def test_comparison_operator_requires_pattern(self):
        """Reject omitted and null patterns when the operator needs a value."""
        for criterion in ({"type": "equals"}, {"type": "equals", "pattern": None}):
            with self.subTest(criterion=criterion):
                with self.assertRaisesRegex(
                    ValueValidationException, "no pattern specified"
                ):
                    validate_criteria({"trigger.org_id": criterion})

    def test_existence_criterion_does_not_skip_other_criteria(self):
        """Validate comparison criteria that follow an existence check."""
        criteria = {
            "trigger.org_id": {"type": "exists"},
            "trigger.enabled": {"type": "equals"},
        }
        with self.assertRaisesRegex(
            ValueValidationException, "For field: trigger.enabled"
        ):
            validate_criteria(criteria)
