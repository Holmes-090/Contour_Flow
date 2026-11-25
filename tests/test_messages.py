# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests for core.messages (plain Python)."""

import json
import unittest

from contour_flow.core import messages as m


class MessageTests(unittest.TestCase):
    def test_message_is_a_string_with_severity(self):
        note = m.info("a note")
        self.assertEqual(note, "a note")
        self.assertEqual(m.severity_of(note), m.INFO)
        self.assertEqual(json.dumps([note]), '["a note"]')  # goes into metadata like any text
        self.assertEqual(" ".join([note, "x"]), "a note x")

    def test_plain_strings_are_warnings(self):
        self.assertEqual(m.severity_of("text"), m.WARNING)
        self.assertEqual(m.severity_of(m.Message("text")), m.WARNING)

    def test_filter_and_bad_severity(self):
        items = ["w", m.info("i"), m.Message("e", m.ERROR)]
        self.assertEqual(m.with_severity(items, m.WARNING), ["w"])
        self.assertEqual(m.with_severity(items, m.INFO), ["i"])
        self.assertEqual(m.with_severity(items, m.ERROR), ["e"])
        with self.assertRaises(ValueError):
            m.Message("x", "purple")


if __name__ == "__main__":
    unittest.main()
