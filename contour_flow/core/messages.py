# SPDX-License-Identifier: GPL-2.0-or-later
"""Message severity: one scale for the summary, status text and message bars.

Pure Python, no ``qgis`` import.

* ``ERROR`` (red): blocking. The run cannot start, or it failed.
* ``WARNING`` (amber): questionable input or interpretation. The user may
  continue, but should look.
* ``INFO`` (neutral): something worth knowing that needs no action.

A ``Message`` is an ordinary string that also knows its severity, so it can
be joined, logged and stored in metadata like any other text. A plain string
in a list of warnings counts as a ``WARNING``.
"""

ERROR = "error"
WARNING = "warning"
INFO = "info"
SEVERITIES = (ERROR, WARNING, INFO)


class Message(str):
    """A string with a ``severity``."""

    severity = WARNING

    def __new__(cls, text, severity=WARNING):
        if severity not in SEVERITIES:
            raise ValueError(f"Unknown severity: {severity!r}")
        message = super().__new__(cls, text)
        message.severity = severity
        return message


def info(text):
    return Message(text, INFO)


def severity_of(message):
    """Severity of a ``Message``; plain strings are warnings."""
    return getattr(message, "severity", WARNING)


def with_severity(messages, severity):
    return [m for m in messages if severity_of(m) == severity]
