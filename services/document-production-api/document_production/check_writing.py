#!/usr/bin/env python3
"""Flag text that reads as machine-written, and documents not ready to send.

Checks Thai and English prose in Markdown, plain text or DOCX against the
rules in ../references/ (stock phrases, chatbot residue, translated-Thai
patterns, punctuation habits, list and heading shape) and, with --type, the
sections and proportions that document type needs. Standard library only.

    python3 check_writing.py report.md --type report
    python3 check_writing.py draft.docx --json
    cat note.txt | python3 check_writing.py - --type email

Exit codes: 0 ready, 1 findings at or above --fail-on, 2 usage or read error.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from xml.etree import ElementTree

SEVERITY_WEIGHT = {"high": 10, "medium": 4, "low": 1}
SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2}
DOC_TYPES = (
    "generic",
    "report",
    "proposal",
    "memo",
    "email",
    "status",
    "post",
    "template",
)
OUTWARD_TYPES = {"report", "proposal", "memo", "email", "status", "post"}

THAI_CHAR = re.compile(r"[฀-๿]")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019-]*")
EMOJI = re.compile("[\U0001f300-\U0001faff☀-➿⭐✅❌]")


@dataclass
class Finding:
    rule: str
    severity: str
    line: int
    message: str
    fix: str
    text: str = ""


@dataclass
class Report:
    path: str
    doc_type: str
    score: int
    verdict: str
    stats: dict[str, int]
    findings: list[Finding] = field(default_factory=list)


@dataclass
class Line:
    number: int
    kind: str  # heading | bullet | table | prose
    text: str
    level: int = 0


# --- Rule data -------------------------------------------------------------
# (pattern, severity, message, fix). English patterns are case-insensitive
# regexes; Thai patterns are regexes over the raw text.

# Closing lines a chatbot adds after the content. First person only: "We hope"
# and "hope to" are ordinary business English.
HOPE_EN = (
    r"\b(?:I )?hope (?:this|that|it) helps\b"
    r"|\bI hope (?:this|that|the above|the information(?: above)?"
    r"|this (?:proposal|document|report|summary|information|draft|guide|overview))"
    r" (?:is|was|will be|proves|has been) (?:helpful|useful)\b"
)
RESIDUE_EN = [
    (HOPE_EN, "ประโยคปิดแบบแชตบอต", "ลบทิ้ง"),
    (
        r"\b(let me know|feel free to (reach out|ask|contact))\b",
        "ประโยคเสนอช่วยแบบแชตบอต",
        "ลบ หรือเขียนสิ่งที่อยากให้ผู้อ่านทำให้ชัด",
    ),
    (
        r"\bas an AI (language model|assistant|model)\b|\bI(\u2019|')?m (just )?an AI\b",
        "ข้อความจาก AI หลุดมา",
        "ลบทิ้ง",
    ),
    (
        r"^\s*(certainly|absolutely|of course|sure)[!,.]",
        "คำขึ้นต้นแบบแชตบอต",
        "เริ่มที่เนื้อหาเลย",
    ),
    (r"\bgreat question\b", "คำชมคำถามแบบแชตบอต", "ลบทิ้ง"),
    (
        r"^\s*here(\u2019|')?s (a|an|the|your) (draft|revised|updated|summary|version|list|breakdown|quick|rewritten)\b",
        "คำขึ้นต้นแบบส่งงานของแชตบอต",
        "เริ่มที่เนื้อหาเลย",
    ),
]
# "หวังว่า<what was just written>จะเป็นประโยชน์/ช่วย" closes a chatbot reply. Without a
# noun only "จะเป็นประโยชน์" counts: "ทีมหวังว่าจะช่วยลูกค้า..." is an ordinary sentence.
WRITTEN_TH = (
    r"(?:ข้อมูล|คำตอบ|บทความ|ข้อเสนอ|เอกสาร|รายงาน|ใบเสนอราคา|บทสรุป|สรุป|เนื้อหา"
    r"|คำแนะนำ|แนวทาง|ตัวอย่าง|ร่าง|ข้อความ|คำอธิบาย)"
    r"(?:\s*(?:ทั้งหมด|ข้างต้น|ฉบับนี้|นี้|ดังกล่าว|เหล่านี้|ที่ให้ไป|ที่ส่งมา))*"
)
USEFUL_TH = r"(?:เป็นประโยชน์|มีประโยชน์)"
HOPE_TH = (
    rf"หวัง(?:เป็นอย่างยิ่ง)?ว่า\s*(?:{WRITTEN_TH}\s*จะ\s*(?:{USEFUL_TH}|ช่วย)|จะ\s*{USEFUL_TH})"
    rf"|ขอให้\s*{WRITTEN_TH}\s*{USEFUL_TH}"
)
RESIDUE_TH = [
    (HOPE_TH, "ประโยคปิดแบบแชตบอต", "ลบทิ้ง"),
    (
        r"หากมี(คำถาม|ข้อสงสัย)(เพิ่มเติม)?",
        "ประโยคเสนอช่วยแบบแชตบอต",
        "ลบ หรือบอกช่องทางติดต่อให้ตรง ๆ",
    ),
    (r"(ยินดี|พร้อม)ให้ความช่วยเหลือ", "ประโยคเสนอช่วยแบบแชตบอต", "ลบทิ้ง"),
    (r"ในฐานะ ?(AI|เอไอ|ผู้ช่วย)", "ข้อความจาก AI หลุดมา", "ลบทิ้ง"),
    (r"คำถามที่ดี(มาก)?", "คำชมคำถามแบบแชตบอต", "ลบทิ้ง"),
    (r"^\s*(แน่นอน|ได้เลย|ได้สิ)(ครับ|ค่ะ|คะ)?[!\uff01]", "คำขึ้นต้นแบบแชตบอต", "เริ่มที่เนื้อหาเลย"),
]

CLICHE_EN = [
    (r"\bdelv(e|es|ing) into\b", "delve into", "look at / cover"),
    (r"\b(rich |vibrant )?tapestry\b", "tapestry", "เขียนตรง ๆ ว่าหมายถึงอะไร"),
    (r"\b(a )?testament to\b", "testament to", "shows"),
    (
        r"\bin today'?s (fast-paced|digital|ever-changing|modern)\b",
        "in today's fast-paced ...",
        "ลบ แล้วเริ่มที่ประเด็น",
    ),
    (
        r"\bever-(evolving|changing) (landscape|world)\b",
        "ever-evolving landscape",
        "ลบทิ้ง",
    ),
    (
        r"\bnavigat(e|ing) the (complexities|intricacies|(ever-)?(changing|evolving) (landscape|world))\b",
        "navigate the complexities",
        "เขียนว่าต้องทำอะไร",
    ),
    (
        r"\bit(\u2019|')?s (important|worth|crucial) (to note|noting|to remember)\b",
        "it's important to note",
        "ลบ แล้วพูดเรื่องนั้นเลย",
    ),
    (
        r"\bit is (important|worth) (to note|noting)\b",
        "it is worth noting",
        "ลบ แล้วพูดเรื่องนั้นเลย",
    ),
    (r"\bgame[- ]chang(er|ing)\b", "game-changer", "บอกผลที่วัดได้แทน"),
    (
        r"\bunlock(s|ing)? (the |your |its )?(full )?potential\b",
        "unlock the potential",
        "บอกผลที่วัดได้แทน",
    ),
    (r"\bharness(es|ing)? the power\b", "harness the power", "use"),
    (r"\bembark(s|ing)? on\b", "embark on", "start"),
    (r"\ba myriad of\b|\ba plethora of\b", "a myriad / plethora of", "many หรือใส่ตัวเลข"),
    (r"\bin the realm of\b", "in the realm of", "in"),
    (r"\bseamless(ly)?\b", "seamless", "บอกว่าง่ายอย่างไร"),
    (
        r"\bholistic\b|\bsynergistic\b|\bparadigm shift\b",
        "holistic / synergistic / paradigm shift",
        "เขียนตรง ๆ",
    ),
    (
        r"\blet(\u2019|')?s (dive|delve) (in|into)\b|\b(take|takes|taking) a deep dive\b|\bdeep[- ]dives? into\b",
        "let's dive in / deep dive into",
        "ลบ หรือ look closely at",
    ),
    (
        r"\bstands? as a\b|\bserves? as a (crucial|vital|key)\b",
        "stands as / serves as a crucial",
        "is",
    ),
    (
        r"\bin conclusion\b|\bto sum up\b|\bin summary,",
        "in conclusion",
        "ลบ ย่อหน้าสุดท้ายควรบอกสิ่งที่ต้องทำต่อ",
    ),
    (
        r"\bwhether you(\u2019|')?re an? .{1,40} or an? ",
        "whether you're a ... or a ...",
        "บอกว่าเขียนให้ใครอ่าน",
    ),
    (
        r"(^|[.!?]\s+)here(\u2019|')?s (what|why|how|the thing|the kicker|the catch)\b",
        "Here's what/why/how ...",
        "พูดเรื่องนั้นเลย ไม่ต้องเกริ่น",
    ),
    (
        r"\bthe (real |hard |best )?(part|secret|truth|answer)\?\s|\bthe result\?\s",
        "คำถามเกริ่นแล้วตอบเอง (The result? ...)",
        "เขียนเป็นประโยคบอกเล่า",
    ),
]
CLICHE_TH = [
    (r"ในยุค(ปัจจุบัน|ดิจิทัล|ดิจิตอล|ที่เทคโนโลยี)", "ในยุคปัจจุบัน/ยุคดิจิทัล", "ลบ แล้วเริ่มที่ประเด็น"),
    (r"ในโลกที่(เปลี่ยนแปลง|หมุนเร็ว|ไม่หยุดนิ่ง)", "ในโลกที่เปลี่ยนแปลง...", "ลบ แล้วเริ่มที่ประเด็น"),
    (r"(มา|เรามา|พา(คุณ)?ไป)เจาะลึก", "มาเจาะลึก", "ลบ หรือเขียนว่าจะดูเรื่องอะไร"),
    (
        r"ไม่ใช่(แค่|เพียง)(แต่)?.{1,40}(แต่|หาก)(ยัง|คือ|เป็น)",
        "ไม่ใช่แค่...แต่ยัง...",
        "พูดสิ่งที่สำคัญตรง ๆ ประโยคเดียว",
    ),
    (r"ปลดล็อก(ศักยภาพ|พลัง)", "ปลดล็อกศักยภาพ", "บอกผลที่วัดได้แทน"),
    (r"ยกระดับ.{0,20}(ไปอีกขั้น|สู่ระดับใหม่)", "ยกระดับไปอีกขั้น", "บอกว่าดีขึ้นเท่าไร"),
    (r"ไร้รอยต่อ", "ไร้รอยต่อ", "บอกว่าง่ายอย่างไร"),
    (r"(เป็น|ถือเป็น)(หัวใจ|กุญแจ)สำคัญ", "เป็นกุญแจ/หัวใจสำคัญ", "บอกว่าสำคัญเพราะอะไร"),
    (
        r"ในบทความนี้|บทความนี้จะพา|จะพาไป(รู้จัก|ทำความรู้จัก)",
        "ในบทความนี้จะพาไป...",
        "เริ่มที่เนื้อหาเลย",
    ),
    (r"ก้าวข้าม(ขีดจำกัด|ทุกข้อจำกัด)", "ก้าวข้ามขีดจำกัด", "เขียนตรง ๆ"),
    (r"(สิ่ง)?ที่น่าสนใจ(ก็)?คือ", "ที่น่าสนใจคือ", "ลบ แล้วพูดเรื่องนั้นเลย"),
    (
        r"(โดย|กล่าวโดย)สรุป(แล้ว)?[ ,]|^\s*สรุปแล้ว",
        "โดยสรุป (ในเนื้อความ)",
        "ลบ ย่อหน้าสุดท้ายควรบอกสิ่งที่ต้องทำต่อ",
    ),
    (r"เปรียบเสมือน", "เปรียบเสมือน", "เขียนตรง ๆ หรือใช้ตัวอย่างจริง"),
]

# Words that are fine once and tiring when repeated. Flagged when used >= 3 times.
OVERUSED_EN = [
    "leverage",
    "robust",
    "crucial",
    "pivotal",
    "elevate",
    "foster",
    "streamline",
    "empower",
    "comprehensive",
    "furthermore",
    "moreover",
    "additionally",
    "ultimately",
    "notably",
    "enhance",
    "showcase",
    "underscore",
    "vital",
    "landscape",
    "journey",
    "transformative",
    "innovative",
    "cutting-edge",
    "meticulous",
    "synergy",
]
OVERUSED_TH = [
    "อย่างมีประสิทธิภาพ",
    "อย่างยั่งยืน",
    "ยกระดับ",
    "ขับเคลื่อน",
    "เสริมสร้าง",
    "ครอบคลุม",
    "ตอบโจทย์",
    "มุ่งมั่น",
    "นอกจากนี้",
    "อย่างไรก็ตาม",
    "ทั้งนี้",
    "ถือเป็น",
    "ถือได้ว่า",
    "สิ่งสำคัญ",
    "เป็นสิ่งสำคัญ",
    "อย่างครบถ้วน",
    "อย่างต่อเนื่อง",
    "ศักยภาพ",
    "นวัตกรรม",
    "ประสบการณ์ที่ดี",
    "อย่างแท้จริง",
]

# Translated-Thai patterns: (pattern, per-1000-Thai-chars limit or 0 = flag each, message, fix)
TRANSLATIONESE_TH = [
    (
        r"ทำการ(?=[ก-ฮ])",
        0,
        "'ทำการ' นำหน้ากริยา เป็นสำนวนแปล",
        "ตัด 'ทำการ' ออก เช่น ทำการตรวจสอบ → ตรวจสอบ",
    ),
    (
        r"ได้รับการ(?=[ก-ฮ])",
        0,
        "'ได้รับการ...' เป็นประโยคกรรมแบบแปล",
        "บอกว่าใครทำ เช่น ได้รับการอนุมัติ → ผู้จัดการอนุมัติแล้ว",
    ),
    (r"ในการที่จะ", 0, "'ในการที่จะ' ยาวเกินจำเป็น", "ใช้ 'เพื่อ'"),
    (
        r"มีการ(?=[ก-ฮ])",
        3.0,
        "'มีการ...' ถี่เกินไป",
        "บอกว่าใครทำอะไร เช่น มีการปรับปรุง → ทีมปรับ",
    ),
    (r"ซึ่ง", 4.0, "'ซึ่ง' ถี่เกินไป ประโยคยาวแบบแปล", "ตัดเป็นสองประโยค"),
    (r"ถูก(?=[ก-ฮ])", 3.0, "'ถูก...' (ประโยคกรรม) ถี่เกินไป", "บอกว่าใครทำ"),
]

# Template gaps: a bracket that names what to fill in, a bracket of Thai words
# alone (``[วันที่ถ่าย]``: Thai prose does not put words in square brackets, and
# Thai digits are left out so ``[๑]`` references pass), TODO/TBD, lorem ipsum
# and ``{{mustache}}`` slots. A bracket followed by ``(`` is a Markdown link.
PLACEHOLDER = re.compile(
    r"\[(?:[^\]\n]*?(?:YYYY|yyyy|name|Name|date|Date|DATE|insert|Insert|INSERT|ชื่อ|ระบุ|ใส่|กรอก|เติม"
    r"|TODO|TBD|placeholder|[A-Z]+-ID|X{2,}|\.\.\.)[^\]\n]*)\](?!\()"
    r"|\[[\u0e01-\u0e4e][\u0e01-\u0e4e ]{1,39}\](?!\()"
    r"|\bTODO\b|\bTBD\b|\blorem ipsum\b|\{\{[^}]+\}\}"
)

# Sections each outward document type needs: group -> heading keywords (lowercase).
SHAPES: dict[str, dict[str, list[str]]] = {
    "report": {
        "summary": [
            "summary",
            "executive summary",
            "overview",
            "สรุป",
            "บทสรุป",
            "ภาพรวม",
            "ใจความสำคัญ",
        ],
        "findings": [
            "finding",
            "result",
            "analysis",
            "ผล",
            "ข้อค้นพบ",
            "สิ่งที่พบ",
            "รายละเอียด",
            "วิเคราะห์",
        ],
        "next": [
            "next step",
            "recommend",
            "action",
            "decision",
            "ข้อเสนอแนะ",
            "สิ่งที่ต้องทำ",
            "ขั้นต่อไป",
            "ขั้นตอนถัดไป",
            "สิ่งที่ขอ",
            "ต้องตัดสินใจ",
        ],
    },
    "proposal": {
        "summary": ["summary", "overview", "สรุป", "ภาพรวม", "ที่มา"],
        "scope": ["scope", "deliverable", "ขอบเขต", "สิ่งที่ส่งมอบ", "สิ่งที่จะได้"],
        "timeline": [
            "timeline",
            "schedule",
            "milestone",
            "ระยะเวลา",
            "แผนงาน",
            "กำหนดการ",
            "ไทม์ไลน์",
        ],
        "price": [
            "price",
            "pricing",
            "fee",
            "cost",
            "investment",
            "ราคา",
            "ค่าใช้จ่าย",
            "ค่าบริการ",
            "งบประมาณ",
        ],
        "terms": [
            "assumption",
            "exclusion",
            "not included",
            "term",
            "ไม่รวม",
            "เงื่อนไข",
            "สมมติฐาน",
            "ข้อตกลง",
        ],
        "next": [
            "next step",
            "acceptance",
            "validity",
            "ขั้นตอนถัดไป",
            "ขั้นต่อไป",
            "การตอบรับ",
            "ยืนยัน",
            "อายุใบเสนอ",
        ],
    },
    "status": {
        "done": ["done", "completed", "progress", "ทำแล้ว", "เสร็จ", "ความคืบหน้า"],
        "next": ["next", "plan", "ต่อไป", "แผน", "สัปดาห์หน้า"],
        "blockers": [
            "blocker",
            "risk",
            "issue",
            "ติดขัด",
            "ปัญหา",
            "ความเสี่ยง",
            "ต้องการความช่วยเหลือ",
        ],
    },
}
# Length limits in "units" (English words + Thai characters / 4).
MAX_UNITS = {"memo": 600, "email": 250, "status": 400, "post": 450}
NO_HEADINGS = {"email", "post"}


# --- Reading ---------------------------------------------------------------


def read_docx(path: Path) -> str:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    out: list[str] = []
    for para in root.iter(f"{{{ns['w']}}}p"):
        text = "".join(node.text or "" for node in para.iter(f"{{{ns['w']}}}t"))
        style = para.find("w:pPr/w:pStyle", ns)
        style_id = style.get(f"{{{ns['w']}}}val", "") if style is not None else ""
        level = re.match(r"(?i)(heading|หัวเรื่อง)\s*(\d)", style_id)
        if style_id.lower() == "title":
            text = f"# {text}"
        elif level:
            text = f"{'#' * (int(level.group(2)) + 1)} {text}"
        elif para.find("w:pPr/w:numPr", ns) is not None:
            text = f"- {text}"
        out.append(text)
    return "\n".join(out)


def read_input(source: str) -> str:
    if source == "-":
        return sys.stdin.read()
    path = Path(source)
    if path.suffix.lower() == ".docx":
        return read_docx(path)
    return path.read_text(encoding="utf-8")


def split_lines(text: str) -> list[Line]:
    """Classify lines, dropping frontmatter, code, HTML comments and blank lines."""
    lines: list[Line] = []
    raw = text.splitlines()
    start = 0
    if raw and raw[0].strip() == "---":
        for i in range(1, len(raw)):
            if raw[i].strip() == "---":
                start = i + 1
                break
    in_code = in_comment = False
    for index in range(start, len(raw)):
        line = raw[index]
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if in_code:
            continue
        if "<!--" in stripped and "-->" not in stripped:
            in_comment = True
            continue
        if in_comment:
            in_comment = "-->" not in stripped
            continue
        if not stripped or re.fullmatch(r"[-=|: ]+", stripped):
            continue
        clean = re.sub(r"`[^`]*`", "", stripped)
        clean = re.sub(r"https?://\S+", "", clean)
        clean = re.sub(r"<!--.*?-->", "", clean)
        clean = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", clean)
        heading = re.match(r"(#{1,6})\s+(.*)", clean)
        if heading:
            lines.append(
                Line(index + 1, "heading", heading.group(2), len(heading.group(1)))
            )
        elif clean.startswith("|"):
            lines.append(Line(index + 1, "table", clean))
        elif re.match(r"([-*+]|\d+[.)])\s+", clean):
            lines.append(
                Line(
                    index + 1,
                    "bullet",
                    re.sub(r"^([-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?", "", clean),
                )
            )
        elif clean.startswith(">"):
            lines.append(Line(index + 1, "prose", clean.lstrip("> ")))
        else:
            lines.append(Line(index + 1, "prose", clean))
    return lines


def units(text: str) -> float:
    return len(LATIN_WORD.findall(text)) + len(THAI_CHAR.findall(text)) / 4


def snippet(text: str, start: int = 0, width: int = 70) -> str:
    begin = max(0, start - 15)
    part = text[begin : begin + width].strip()
    return ("…" if begin else "") + part + ("…" if begin + width < len(text) else "")


# --- Checks ----------------------------------------------------------------


def check_phrases(lines: list[Line], findings: list[Finding]) -> None:
    groups = [
        (RESIDUE_EN, re.IGNORECASE | re.MULTILINE, "residue", "high"),
        (RESIDUE_TH, re.MULTILINE, "residue", "high"),
    ]
    for rules, flags, rule, severity in groups:
        for line in lines:
            for pattern, message, fix in rules:
                match = re.search(pattern, line.text, flags)
                if match:
                    findings.append(
                        Finding(
                            rule,
                            severity,
                            line.number,
                            message,
                            fix,
                            snippet(line.text, match.start()),
                        )
                    )
    cliche_groups: list[tuple[list[tuple[str, str, str]], re.RegexFlag]] = [
        (CLICHE_EN, re.IGNORECASE),
        (CLICHE_TH, re.RegexFlag(0)),
    ]
    for rules, flags in cliche_groups:
        for line in lines:
            for pattern, label, fix in rules:
                match = re.search(pattern, line.text, flags | re.MULTILINE)
                if match:
                    findings.append(
                        Finding(
                            "cliche",
                            "medium",
                            line.number,
                            f"สำนวนที่ AI ชอบใช้: {label}",
                            fix,
                            snippet(line.text, match.start()),
                        )
                    )


def check_overused(lines: list[Line], findings: list[Finding]) -> None:
    body = [line for line in lines if line.kind != "table"]
    for words, is_thai in ((OVERUSED_EN, False), (OVERUSED_TH, True)):
        for word in words:
            pattern = re.escape(word) if is_thai else rf"\b{re.escape(word)}\b"
            hits = [
                line.number
                for line in body
                for _ in re.finditer(
                    pattern, line.text, 0 if is_thai else re.IGNORECASE
                )
            ]
            if len(hits) >= 3:
                severity = "medium" if len(hits) >= 6 else "low"
                where = ", ".join(str(n) for n in hits[:6]) + (
                    " …" if len(hits) > 6 else ""
                )
                findings.append(
                    Finding(
                        "overused-word",
                        severity,
                        hits[0],
                        f"ใช้คำ '{word}' {len(hits)} ครั้ง (บรรทัด {where})",
                        "เก็บไว้ที่จำเป็นที่สุดครั้งเดียว ที่เหลือเขียนให้เจาะจงกว่านี้หรือลบ",
                    )
                )


def check_thai(
    lines: list[Line], findings: list[Finding], thai_chars: int, outward: bool
) -> None:
    if thai_chars < 80:
        return
    prose = [line for line in lines if line.kind in ("prose", "bullet")]
    for pattern, limit, message, fix in TRANSLATIONESE_TH:
        hits = [(line, m) for line in prose for m in re.finditer(pattern, line.text)]
        if not hits:
            continue
        if limit == 0:
            for line, match in hits[:8]:
                findings.append(
                    Finding(
                        "thai-translationese",
                        "low",
                        line.number,
                        message,
                        fix,
                        snippet(line.text, match.start()),
                    )
                )
        else:
            rate = len(hits) / thai_chars * 1000
            if rate > limit and len(hits) >= 3:
                findings.append(
                    Finding(
                        "thai-translationese",
                        "medium",
                        hits[0][0].number,
                        f"{message} ({len(hits)} ครั้ง, {rate:.1f} ต่อ 1,000 ตัวอักษร)",
                        fix,
                    )
                )
    reported = 0
    for line in prose:
        if not THAI_CHAR.search(line.text):
            continue
        for match in re.finditer(r"[,\uff0c]\s*(และ|หรือ)", line.text):
            if reported < 6:
                findings.append(
                    Finding(
                        "thai-punctuation",
                        soften("medium", outward),
                        line.number,
                        "ใส่จุลภาคก่อน 'และ/หรือ' แบบภาษาอังกฤษ",
                        "ภาษาไทยเว้นวรรคแทน: ก ข และ ค",
                        snippet(line.text, match.start()),
                    )
                )
                reported += 1
        dash = re.search(
            r"[฀-๿]\s*[\u2014\u2013]\s*[฀-๿]|[฀-๿]\s+[\u2014\u2013]\s|\s[\u2014\u2013]\s+[฀-๿]",
            line.text,
        )
        if dash and reported < 6:
            findings.append(
                Finding(
                    "thai-punctuation",
                    soften("medium", outward),
                    line.number,
                    "ขีดยาว (\u2014) กลางประโยคไทย เป็นนิสัยของข้อความที่ AI เขียน",
                    "ใช้เว้นวรรค จุลภาค หรือแยกประโยค",
                    snippet(line.text, dash.start()),
                )
            )
            reported += 1
    text = "\n".join(line.text for line in prose)
    male = len(re.findall(r"ครับ", text))
    female = len(re.findall(r"ค่ะ|คะ(?=\s|$|[.!?,)])", text, re.MULTILINE))
    if male and female:
        first = next(
            (
                line.number
                for line in prose
                if re.search(r"ค่ะ|คะ(?=\s|$|[.!?,)])", line.text)
            ),
            prose[0].number,
        )
        findings.append(
            Finding(
                "thai-politeness",
                "medium",
                first,
                f"ใช้ทั้ง 'ครับ' ({male}) และ 'ค่ะ/คะ' ({female}) ในเอกสารเดียว",
                "เลือกแบบเดียวทั้งฉบับ",
            )
        )


def soften(severity: str, outward: bool) -> str:
    """Style habits count less in internal notes than in documents people receive."""
    return severity if outward or severity != "medium" else "low"


def check_english(
    lines: list[Line], findings: list[Finding], words: int, outward: bool
) -> None:
    prose = [line for line in lines if line.kind == "prose"]
    body = [line for line in lines if line.kind in ("prose", "bullet")]
    dashes = [
        line
        for line in body
        for _ in re.finditer(r"[A-Za-z,)]\s*\u2014\s*[A-Za-z(]", line.text)
    ]
    if words >= 80 and len(dashes) >= 3 and len(dashes) / words * 1000 > 6:
        findings.append(
            Finding(
                "em-dash",
                soften("medium", outward),
                dashes[0].number,
                f"ขีดยาว (\u2014) {len(dashes)} ครั้งใน {words} คำ เป็นนิสัยของข้อความที่ AI เขียน",
                "เปลี่ยนส่วนใหญ่เป็นจุด จุลภาค หรือวงเล็บ",
            )
        )
    contrast = re.compile(
        r"\b(?:is|are|was|were)(?:n[\u2019']t| not)\b(?: (?:just|only|merely|simply|about))?[^.!?\u2014\u2013;]{1,70}"
        r"(?:[.;\u2014\u2013]|,)\s*(?:it|they|that|this|the \w+)(?:[\u2019']s|[\u2019']re| is| are| was| were)\b"
        r"|\b(?:it|this|that)[\u2019']?s not (?:just |only |merely |simply |about )?[^.!?;]{1,60}?[,;\u2014\u2013]\s*(?:it[\u2019']s|but|rather)\b",
        re.IGNORECASE,
    )
    for line in body:
        match = contrast.search(line.text)
        if match:
            findings.append(
                Finding(
                    "not-x-but-y",
                    soften("medium", outward),
                    line.number,
                    "โครง 'ไม่ใช่ X แต่เป็น Y' (X isn't ... It's ...) ที่ AI ชอบใช้",
                    "พูดสิ่งที่เป็นจริงตรง ๆ ไม่ต้องตั้งสิ่งที่ไม่ใช่ขึ้นมาก่อน",
                    snippet(line.text, match.start()),
                )
            )
    sentences = [
        s
        for line in prose
        for s in re.split(r"(?<=[.!?])\s+", line.text)
        if len(LATIN_WORD.findall(s)) >= 3
    ]
    if len(sentences) >= 12:
        lengths = [len(LATIN_WORD.findall(s)) for s in sentences]
        mean = statistics.mean(lengths)
        spread = statistics.pstdev(lengths) / mean if mean else 0
        if spread < 0.35:
            findings.append(
                Finding(
                    "uniform-sentences",
                    "low",
                    prose[0].number,
                    f"ประโยคยาวพอ ๆ กันหมด (เฉลี่ย {mean:.0f} คำ) อ่านแล้วเป็นจังหวะเครื่อง",
                    "สลับประโยคสั้นกับยาว",
                )
            )
        triads = sum(
            1 for s in sentences if re.search(r"\b\w+, \w+(?: \w+)?,? and \w+", s)
        )
        if triads >= 4 and triads / len(sentences) > 0.25:
            findings.append(
                Finding(
                    "triads",
                    "low",
                    prose[0].number,
                    f"รายการสามอย่าง 'A, B, and C' {triads} ประโยค",
                    "เลือกอันที่สำคัญจริง ไม่ต้องครบสามทุกครั้ง",
                )
            )


def check_shape(lines: list[Line], findings: list[Finding], doc_type: str) -> None:
    outward = doc_type in OUTWARD_TYPES
    headings = [line for line in lines if line.kind == "heading"]
    findings.extend(
        Finding(
            "emoji-heading",
            "medium" if outward else "low",
            line.number,
            "อีโมจิในหัวข้อ",
            "ลบอีโมจิออกจากหัวข้อ",
            line.text[:70],
        )
        for line in headings
        if EMOJI.search(line.text)
    )
    run: list[Line] = []
    for line in [*lines, Line(0, "end", "")]:
        if line.kind == "bullet" and re.match(
            r"\*\*[^*]{1,40}\*\*\s*[:\uff1a\u2014\u2013-]|\*\*[^*]{1,40}[:\uff1a]\*\*",
            line.text,
        ):
            run.append(line)
            continue
        if len(run) >= 3:
            findings.append(
                Finding(
                    "bold-label-list",
                    soften("medium", outward),
                    run[0].number,
                    f"รายการ {len(run)} ข้อขึ้นต้นด้วยคำตัวหนาตามด้วยโคลอนทุกข้อ",
                    "เขียนเป็นย่อหน้า หรือทำเป็นตาราง",
                )
            )
        run = []
    body_units = units(" ".join(line.text for line in lines if line.kind != "heading"))
    if outward and len(headings) >= 5 and body_units / len(headings) < 35:
        findings.append(
            Finding(
                "heading-dense",
                "medium",
                headings[0].number,
                f"หัวข้อ {len(headings)} อัน แต่เนื้อหาเฉลี่ยแค่ {body_units / len(headings):.0f} คำต่อหัวข้อ",
                "รวมหัวข้อย่อยที่สั้นเข้าด้วยกัน",
            )
        )
    bullets = sum(1 for line in lines if line.kind == "bullet")
    prose = sum(1 for line in lines if line.kind == "prose")
    if (
        doc_type in ("report", "proposal", "memo")
        and bullets + prose >= 10
        and bullets / (bullets + prose) > 0.7
    ):
        findings.append(
            Finding(
                "bullet-heavy",
                "medium",
                lines[0].number,
                f"เนื้อหา {bullets} จาก {bullets + prose} บรรทัดเป็นข้อ ๆ",
                "เหตุผลและข้อสรุปควรเป็นประโยคเต็ม ใช้ข้อ ๆ เฉพาะรายการจริง",
            )
        )
    if doc_type != "post":
        bangs = [line for line in lines if "!" in line.text.replace("!=", "")]
        findings.extend(
            Finding(
                "exclamation",
                "low",
                line.number,
                "เครื่องหมายตกใจในเอกสารงาน",
                "ใช้จุดหรือไม่ใส่",
                snippet(line.text, line.text.find("!")),
            )
            for line in bangs[:3]
        )
    if doc_type in NO_HEADINGS:
        findings.extend(
            Finding(
                "markdown-residue",
                "medium",
                line.number,
                f"{doc_type} ไม่ควรมีหัวข้อ",
                "เขียนเป็นย่อหน้าธรรมดา",
                line.text[:70],
            )
            for line in headings[:2]
        )
        for line in lines:
            if "**" in line.text:
                findings.append(
                    Finding(
                        "markdown-residue",
                        "medium",
                        line.number,
                        "เครื่องหมาย ** ค้างอยู่ จะโผล่ในอีเมลหรือโพสต์",
                        "ลบ **",
                        snippet(line.text, line.text.find("**")),
                    )
                )
                break
    limit = MAX_UNITS.get(doc_type)
    total = units(" ".join(line.text for line in lines))
    if limit and total > limit:
        findings.append(
            Finding(
                "too-long",
                "medium",
                lines[0].number,
                f"ยาวประมาณ {total:.0f} คำ เกิน {limit} คำที่ {doc_type} ควรมี",
                "ตัดเหลือเฉพาะสิ่งที่ผู้อ่านต้องรู้หรือต้องทำ",
            )
        )
    shape = SHAPES.get(doc_type)
    if not shape:
        return
    found: dict[str, int] = {}
    for position, line in enumerate(headings):
        title = line.text.lower()
        for group, keys in shape.items():
            if group not in found and any(key in title for key in keys):
                found[group] = position
    missing = [group for group in shape if group not in found]
    if missing:
        names = ", ".join(missing)
        findings.append(
            Finding(
                "missing-section",
                "high",
                headings[0].number if headings else 1,
                f"{doc_type} ยังไม่มีหัวข้อ: {names}",
                "ดูโครงในหัวข้อ " + doc_type + " ของ references/document-shapes.md",
            )
        )
    if "summary" in found and found["summary"] > 1:
        findings.append(
            Finding(
                "summary-late",
                "medium",
                headings[found["summary"]].number,
                "สรุปไม่ได้อยู่ต้นเอกสาร",
                "ย้ายสรุปขึ้นไปเป็นหัวข้อแรก",
            )
        )
    if "summary" in found and total >= 300:
        index = found["summary"]
        start = headings[index].number
        end = headings[index + 1].number if index + 1 < len(headings) else 10**9
        share = (
            units(" ".join(line.text for line in lines if start < line.number < end))
            / total
        )
        if share > 0.2:
            findings.append(
                Finding(
                    "summary-long",
                    "medium",
                    start,
                    f"สรุปยาว {share:.0%} ของทั้งฉบับ",
                    "สรุปควรสั้นราว 5-15% ของเอกสาร",
                )
            )


def check_ready(lines: list[Line], findings: list[Finding], doc_type: str) -> None:
    if doc_type == "template":
        return
    count = 0
    for line in lines:
        for match in PLACEHOLDER.finditer(line.text):
            if count < 10:
                findings.append(
                    Finding(
                        "placeholder",
                        "high",
                        line.number,
                        "ยังมีช่องว่างจากแม่แบบหรือ TODO ค้างอยู่",
                        "ใส่ข้อมูลจริง หรือเขียน not applicable พร้อมเหตุผล",
                        match.group(0)[:60],
                    )
                )
            count += 1
    if count > 10:
        findings.append(
            Finding(
                "placeholder",
                "high",
                lines[-1].number,
                f"รวมช่องว่างค้าง {count} จุด",
                "ใส่ข้อมูลจริงให้ครบก่อนส่ง",
            )
        )


def check_text(text: str, doc_type: str = "generic", path: str = "-") -> Report:
    if doc_type not in DOC_TYPES:
        raise ValueError(
            f"unknown type {doc_type!r}; choose one of {', '.join(DOC_TYPES)}"
        )
    lines = split_lines(text)
    findings: list[Finding] = []
    joined = "\n".join(line.text for line in lines)
    thai_chars = len(THAI_CHAR.findall(joined))
    words = len(
        LATIN_WORD.findall(
            " ".join(line.text for line in lines if line.kind in ("prose", "bullet"))
        )
    )
    if lines:
        check_phrases(lines, findings)
        check_overused(lines, findings)
        outward = doc_type in OUTWARD_TYPES
        check_thai(lines, findings, thai_chars, outward)
        check_english(lines, findings, words, outward)
        check_shape(lines, findings, doc_type)
        check_ready(lines, findings, doc_type)
    findings.sort(key=lambda f: (-SEVERITY_ORDER[f.severity], f.line))
    penalty = sum(SEVERITY_WEIGHT[f.severity] for f in findings)
    size = max(1.0, units(joined) / 400)
    score = max(0, round(100 - penalty / size**0.5))
    high = any(f.severity == "high" for f in findings)
    verdict = "ready" if score >= 85 and not high else "revise"
    stats = {
        "units": round(units(joined)),
        "thai_chars": thai_chars,
        "english_words": words,
        "lines": len(lines),
    }
    return Report(path, doc_type, score, verdict, stats, findings)


# --- Output ----------------------------------------------------------------

VERDICT_TH = {"ready": "ส่งได้", "revise": "ควรแก้ก่อนส่ง"}
SEVERITY_TH = {"high": "ต้องแก้", "medium": "ควรแก้", "low": "ดูอีกที"}


def render_text(report: Report) -> str:
    out = [
        f"{report.path}: {VERDICT_TH[report.verdict]} (คะแนน {report.score}/100, แบบ {report.doc_type}, ราว {report.stats['units']} คำ)"
    ]
    if not report.findings:
        out.append("  ไม่พบจุดที่ต้องแก้")
    for f in report.findings:
        out.append(f"  บรรทัด {f.line} [{SEVERITY_TH[f.severity]}] {f.message}")
        if f.text:
            out.append(f"      «{f.text}»")
        out.append(f"      แก้: {f.fix}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check Thai/English text for machine-written tells and send-readiness."
    )
    parser.add_argument(
        "files", nargs="+", help="Markdown, text or .docx files; - reads stdin"
    )
    parser.add_argument("--type", default="generic", choices=DOC_TYPES, dest="doc_type")
    parser.add_argument(
        "--json", action="store_true", help="print JSON instead of text"
    )
    parser.add_argument(
        "--fail-on", default="high", choices=["high", "medium", "low", "never"]
    )
    args = parser.parse_args(argv)
    reports: list[Report] = []
    for source in args.files:
        try:
            reports.append(check_text(read_input(source), args.doc_type, source))
        except (
            OSError,
            UnicodeDecodeError,
            zipfile.BadZipFile,
            KeyError,
            ElementTree.ParseError,
        ) as exc:
            print(f"error: {source}: {exc}", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps([asdict(r) for r in reports], ensure_ascii=False, indent=2))
    else:
        print("\n\n".join(render_text(r) for r in reports))
    if args.fail_on == "never":
        return 0
    threshold = SEVERITY_ORDER[args.fail_on]
    failed = any(
        SEVERITY_ORDER[f.severity] >= threshold for r in reports for f in r.findings
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
