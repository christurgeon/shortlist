"""Reads the cell values of one .xlsx sheet with the standard library."""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date, timedelta
from typing import NamedTuple, Optional, Union
from xml.etree import ElementTree as ET

_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_MAX_BYTES = 50_000_000         # unpacked: a small file can unpack to one that fills the memory

Cell = Union[str, float, None]


class Sheet(NamedTuple):
    rows: list[list[Cell]]
    date1904: bool

    def day(self, serial: float) -> date:
        """The date of a serial number. Some workbooks count from 1904 and not from 1900."""
        return (date(1904, 1, 1) if self.date1904 else date(1899, 12, 30)) + timedelta(days=int(serial))


def _column(ref: str) -> int:
    n = 0
    for c in re.match(r"[A-Z]+", ref).group():      # type: ignore[union-attr]
        n = n * 26 + ord(c) - 64
    return n - 1


def _value(c: ET.Element, shared: list[str]) -> Cell:
    kind, v = c.get("t"), c.find(f"{_M}v")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter(f"{_M}t"))
    if v is None or v.text is None or kind == "e":
        return None
    if kind == "s":
        return shared[int(v.text)]
    return v.text if kind in ("str", "d") else float(v.text)


def read(data: bytes, sheet: Optional[str] = None) -> Sheet:
    """The sheet with this name, or the first one. Raises on a file that is not a workbook."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > _MAX_BYTES:
            raise ValueError("the workbook is too large")
        book = ET.fromstring(z.read("xl/workbook.xml"))
        links = {r.get("Id"): r.get("Target") or ""
                 for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        targets = {s.get("name"): links[s.get(_REL)] for s in book.iter(f"{_M}sheet")}
        if sheet is not None and sheet not in targets:
            raise ValueError(f"no sheet '{sheet}' (sheets: {sorted(map(str, targets))})")
        target = targets[sheet] if sheet is not None else next(iter(targets.values()))
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(t.text or "" for t in si.iter(f"{_M}t"))
                      for si in ET.fromstring(z.read("xl/sharedStrings.xml"))]
        body = ET.fromstring(z.read(target.lstrip("/") if target.startswith("/") else f"xl/{target}"))
    rows: list[list[Cell]] = []
    for r in body.iter(f"{_M}row"):
        row: list[Cell] = []
        for c in r:
            at = _column(c.get("r") or "")
            row += [None] * (at + 1 - len(row))
            row[at] = _value(c, shared)
        rows.append(row)
    pr = book.find(f"{_M}workbookPr")
    return Sheet(rows, pr is not None and pr.get("date1904") in ("1", "true"))
