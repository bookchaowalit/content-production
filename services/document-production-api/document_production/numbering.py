"""Running document numbers (``INV-2569-0001``) assigned by the job runner.

The counter lives in the job store (``jobs.sqlite3`` under the output root),
one sequence per series and period. A number is bound to the idempotency key,
so a retry of the same job gets the same number; a failed job gives its number
back when no later number in the series has been handed out.
"""

from __future__ import annotations

from datetime import date

from document_ir import NumberingInput


def numbering_period(numbering: NumberingInput, issue_date: date) -> str:
    """Counter period: the Gregorian issue year for ``yearly``, one period for ``never``."""

    return str(issue_date.year) if numbering.reset == "yearly" else "all"


def format_document_number(numbering: NumberingInput, issue_date: date, locale: str, sequence: int) -> str:
    """``SERIES-YEAR-0001`` (Buddhist year for th-* locales) or ``SERIES-0001``."""

    if numbering.reset == "never":
        return f"{numbering.series}-{sequence:04d}"
    year = issue_date.year + 543 if locale.lower().startswith("th") else issue_date.year
    return f"{numbering.series}-{year}-{sequence:04d}"
