"""Plain-writing gate: block documents that still read as unfinished or machine-written.

Runs the vendored ``check_writing`` checker (from the ``plain-writing`` skill in
``bookchaowalit/platform-agent-skills``) over the text of a validated
``DocumentIR`` before anything is rendered. Only ``high`` findings block a job:
template leftovers (``[ระบุ…]``, ``TODO``, ``{{field}}``) and chatbot residue
(``แน่นอนครับ นี่คือ…``, ``As an AI``). Medium and low findings are recorded in
the manifest and never block.

The checker's layout rules (required sections, summary position, heading and
bullet density, length) are left out: each recipe fixes its own layout, so
they would judge the recipe, not the text the caller sent. Transcripts are
verbatim speech and are not checked.

The result carries rule ids, fixed messages and field locations
(``sections[1].paragraphs[0]``), never the document text itself, so it is safe
in manifests, API errors and traces.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from document_ir import DocumentIR

from . import check_writing

WritingGate = Literal["enforce", "warn"]
WRITING_GATES: tuple[WritingGate, ...] = ("enforce", "warn")

CHECKER_PATH = Path(check_writing.__file__)
CHECKER_SOURCE = {
    "repository": "bookchaowalit/platform-agent-skills",
    "path": "plain-writing/scripts/check_writing.py",
    "commit": "2283d43bc302e608aab9bd0647e840d7a8a46c5c",
    "sha256": "e9f109adfe020c9ab13aecae84fe61d9e60476e9ae403235b7d461c453d3f64a",
}
CHECKER_ID = f"plain-writing/check_writing@{CHECKER_SOURCE['commit'][:7]}"

# Template id (before "@") -> checker document type. Templates not listed are skipped.
TEMPLATE_TYPES: dict[str, str] = {
    "invoice": "report",
    "quotation": "report",
    "credit-note": "report",
    "debit-note": "report",
    "proposal": "proposal",
    "report": "report",
    "spec-sheet": "report",
}
# Rules about layout, which the recipe owns.
LAYOUT_RULES = frozenset(
    {
        "missing-section",
        "summary-late",
        "summary-long",
        "heading-dense",
        "bullet-heavy",
        "too-long",
        "markdown-residue",
    }
)
MAX_RECORDED_FINDINGS = 20


@dataclass(frozen=True)
class WritingResult:
    status: Literal["passed", "blocked", "overridden", "skipped"]
    gate: WritingGate
    doc_type: str | None
    score: int | None = None
    verdict: str | None = None
    counts: dict[str, int] = field(default_factory=dict)
    findings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return self.status == "blocked"

    def to_dict(self) -> dict[str, Any]:
        return {
            "checker": CHECKER_ID,
            "gate": self.gate,
            "status": self.status,
            "doc_type": self.doc_type,
            "score": self.score,
            "verdict": self.verdict,
            "counts": dict(self.counts),
            "findings": list(self.findings),
        }

    def qa_issues(self) -> list[dict[str, str]]:
        """High findings as QA issues for a blocked job (no document text)."""

        return [
            {"code": f"writing_{item['rule'].replace('-', '_')}", "message": f"{item['location']}: {item['message']} ({item['fix']})"}
            for item in self.findings
            if item["severity"] == "high"
        ]


def checker_sha256() -> str:
    return hashlib.sha256(CHECKER_PATH.read_bytes()).hexdigest()


def _one_line(value: str) -> str:
    return " ".join(value.split())


def document_text(ir: DocumentIR) -> tuple[str, dict[int, str]]:
    """Return Markdown-like text of the IR and a map of line number -> field location."""

    pieces: list[tuple[str, str]] = [("title", f"# {_one_line(ir.title)}"), ("customer_name", _one_line(ir.customer_name))]
    for s_index, section in enumerate(ir.sections):
        base = f"sections[{s_index}]"
        pieces.append((f"{base}.heading", f"## {_one_line(section.heading)}"))
        pieces.extend(
            (f"{base}.paragraphs[{p_index}]", _one_line(paragraph))
            for p_index, paragraph in enumerate(section.paragraphs)
            if paragraph.strip()
        )
        for t_index, table in enumerate(section.tables):
            where = f"{base}.tables[{t_index}]"
            pieces.append((f"{where}.headers", "| " + " | ".join(_one_line(cell) for cell in table.headers) + " |"))
            pieces.extend(
                (f"{where}.rows[{r_index}]", "| " + " | ".join(_one_line(cell) for cell in row.cells) + " |")
                for r_index, row in enumerate(table.rows)
            )
        pieces.extend(
            (f"{base}.images[{i_index}].caption", _one_line(image.caption))
            for i_index, image in enumerate(section.images)
            if image.caption and image.caption.strip()
        )
    lines: list[str] = []
    locations: dict[int, str] = {}
    previous_table = False
    for location, text in pieces:
        is_table = text.startswith("|")
        if lines and not (is_table and previous_table):
            lines.append("")
        lines.append(text)
        locations[len(lines)] = location
        previous_table = is_table
    return "\n".join(lines) + "\n", locations


def _location(line: int, locations: dict[int, str]) -> str:
    if line in locations:
        return locations[line]
    earlier = [number for number in locations if number <= line]
    return locations[max(earlier)] if earlier else "document"


def check_document(ir: DocumentIR, gate: WritingGate = "enforce") -> WritingResult:
    """Check the IR text; ``blocked`` only for high findings under the ``enforce`` gate."""

    if gate not in WRITING_GATES:
        raise ValueError(f"unknown writing gate {gate!r}")
    doc_type = TEMPLATE_TYPES.get(ir.template_ref.split("@", 1)[0])
    if doc_type is None:
        return WritingResult(status="skipped", gate=gate, doc_type=None)
    text, locations = document_text(ir)
    report = check_writing.check_text(text, doc_type)
    kept = [finding for finding in report.findings if finding.rule not in LAYOUT_RULES]
    counts = {severity: sum(1 for finding in kept if finding.severity == severity) for severity in ("high", "medium", "low")}
    penalty = sum(check_writing.SEVERITY_WEIGHT[finding.severity] for finding in kept)
    size = max(1.0, check_writing.units(text) / 400)
    score = max(0, round(100 - penalty / size**0.5))
    high = counts["high"] > 0
    verdict = "ready" if score >= 85 and not high else "revise"
    findings = [
        {
            "rule": finding.rule,
            "severity": finding.severity,
            "location": _location(finding.line, locations),
            "message": finding.message,
            "fix": finding.fix,
        }
        for finding in kept[:MAX_RECORDED_FINDINGS]
    ]
    status: Literal["passed", "blocked", "overridden"] = "passed"
    if high:
        status = "blocked" if gate == "enforce" else "overridden"
    return WritingResult(status=status, gate=gate, doc_type=doc_type, score=score, verdict=verdict, counts=counts, findings=findings)
