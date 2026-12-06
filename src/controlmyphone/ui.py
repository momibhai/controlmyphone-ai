"""Turn Android's uiautomator XML dump into a short, numbered element list.

Raw dumps are often 50-200 KB of XML. An AI only needs the things it can read
or press, so we keep elements that have text, a description, a resource id or
that are clickable/scrollable/editable, and print each on one line:

    [7] Button "Directions" id=directions_button (640,535) click
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


@dataclass
class Element:
    index: int
    cls: str
    text: str
    desc: str
    rid: str
    package: str
    bounds: tuple[int, int, int, int]
    flags: list[str] = field(default_factory=list)

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return (x1 + x2) // 2, (y1 + y2) // 2

    @property
    def label(self) -> str:
        return self.text or self.desc

    def short_class(self) -> str:
        return self.cls.rsplit(".", 1)[-1] or "View"

    def line(self) -> str:
        parts = [f"[{self.index}]", self.short_class()]
        if self.text:
            parts.append(_quote(self.text))
        if self.desc and self.desc != self.text:
            parts.append(f"desc={_quote(self.desc)}")
        if self.rid:
            parts.append(f"id={self.rid.split('/')[-1]}")
        cx, cy = self.center
        parts.append(f"({cx},{cy})")
        if self.flags:
            parts.append(" ".join(self.flags))
        return " ".join(parts)

    def matches(self, query: str) -> bool:
        q = query.lower().strip()
        return any(q in s.lower() for s in (self.text, self.desc, self.rid) if s)


def _quote(value: str, limit: int = 80) -> str:
    value = " ".join(value.split())
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return '"' + value.replace('"', "'") + '"'


def _parse_bounds(raw: str) -> tuple[int, int, int, int] | None:
    match = _BOUNDS.search(raw or "")
    if not match:
        return None
    x1, y1, x2, y2 = (int(v) for v in match.groups())
    return x1, y1, x2, y2


def extract_xml(raw: str) -> str:
    """Strip any non-XML noise adb adds before/after the hierarchy."""
    start = raw.find("<?xml")
    if start < 0:
        start = raw.find("<hierarchy")
    end = raw.rfind("</hierarchy>")
    if start < 0 or end < 0:
        raise ValueError("No UI hierarchy found in uiautomator output")
    return raw[start: end + len("</hierarchy>")]


def parse_elements(xml_text: str, screen: tuple[int, int] | None = None) -> list[Element]:
    root = ET.fromstring(extract_xml(xml_text))
    elements: list[Element] = []
    seen: set[tuple] = set()
    width, height = screen or (10**6, 10**6)
    for node in root.iter("node"):
        a = node.attrib
        bounds = _parse_bounds(a.get("bounds", ""))
        if not bounds:
            continue
        x1, y1, x2, y2 = bounds
        # drop invisible / off-screen / zero-size nodes
        if x2 - x1 <= 1 or y2 - y1 <= 1 or x2 <= 0 or y2 <= 0 or x1 >= width or y1 >= height:
            continue
        if a.get("visible-to-user") == "false":
            continue
        text = (a.get("text") or "").strip()
        desc = (a.get("content-desc") or "").strip()
        rid = (a.get("resource-id") or "").strip()
        flags = []
        if a.get("clickable") == "true" or a.get("long-clickable") == "true":
            flags.append("click")
        if a.get("scrollable") == "true":
            flags.append("scroll")
        cls = a.get("class", "")
        if "EditText" in cls or a.get("editable") == "true":
            flags.append("edit")
        if a.get("checkable") == "true":
            flags.append("checked" if a.get("checked") == "true" else "unchecked")
        if a.get("focused") == "true":
            flags.append("focused")
        if a.get("enabled") == "false":
            flags.append("disabled")
        if a.get("password") == "true":
            flags.append("password")
        if not (text or desc or flags):
            continue
        key = (text, desc, bounds)
        if key in seen:
            continue
        seen.add(key)
        elements.append(Element(len(elements) + 1, cls, text, desc, rid,
                                a.get("package", ""), bounds, flags))
    return elements


def render(elements: list[Element], limit: int = 150) -> str:
    if not elements:
        return "(no readable elements - the screen may be a game, video, WebView or still loading; use screenshot)"
    lines = [e.line() for e in elements[:limit]]
    if len(elements) > limit:
        lines.append(f"... {len(elements) - limit} more elements not shown (use find_elements to search)")
    return "\n".join(lines)
