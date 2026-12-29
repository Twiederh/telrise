"""
phonecfg.py - Konfigurationsdateien der Cisco-Telefone (SEP<MAC>.cnf.xml): XML-Kern

Lesen und Schreiben der Dateien (auch mit Praefixen ohne Namespace-Deklaration), Blaetter auflisten, Unterschiede als
Regeln (Wert setzen, Element entfernen, Attribut setzen/entfernen) und Regeln anwenden.
Genutzt von cisco_geraete.py, cisco_medien.py und cisco_templates.py.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path


BASE = Path(__file__).resolve().parent
RE_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,80}\.xml$")
NS_MARK = "__ns__"      # CME-Dateien nutzen Praefixe wie xsi:type ohne Namespace-Deklaration


class CfgError(ValueError):
    pass


# ---------------- XML ----------------

def _mask(text: str) -> str:
    # Praefixe in Attribut- und Elementnamen maskieren, damit der Parser nicht ueber
    # nicht deklarierte Namespaces stolpert
    text = re.sub(r"(\s)([A-Za-z_][\w.-]*):([A-Za-z_][\w.-]*)(\s*=)", rf"\1\2{NS_MARK}\3\4", text)
    return re.sub(r"(</?)([A-Za-z_][\w.-]*):([A-Za-z_][\w.-]*)", rf"\1\2{NS_MARK}\3", text)


def _unmask(text: str) -> str:
    return text.replace(NS_MARK, ":")


def parse(text: str) -> ET.Element:
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text.strip())
    try:
        return ET.fromstring(_mask(text))
    except ET.ParseError as e:
        raise CfgError(f"Kein gültiges XML: {e}")


def serialize(root: ET.Element, decl: bool) -> str:
    body = _unmask(ET.tostring(root, encoding="unicode"))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' if decl else "") + body + "\n"


def index(root: ET.Element) -> dict[str, ET.Element]:
    """Pfad -> Element, Pfad wie device/sipProfile[1]/sipLines[1]/line[2] (Zaehlung je Tag)."""
    out = {}

    def walk(el, path):
        out[path] = el
        counts: dict[str, int] = {}
        for ch in el:
            counts[ch.tag] = counts.get(ch.tag, 0) + 1
            walk(ch, f"{path}/{ch.tag}[{counts[ch.tag]}]")
    walk(root, root.tag)
    return out


def leaf(el: ET.Element) -> bool:
    return len(el) == 0


def diff(orig: ET.Element, new: ET.Element) -> list[dict]:
    """Regeln, die orig in new ueberfuehren (Blattwerte, entfernte Elemente, Attribute)."""
    if orig.tag != new.tag:
        raise CfgError("Das Wurzelelement wurde geändert.")
    a, b = index(orig), index(new)
    rules = []
    for p, el in b.items():
        o = a.get(p)
        if leaf(el) and (o is None or not leaf(o) or (o.text or "").strip() != (el.text or "").strip()):
            rules.append({"op": "set", "path": p, "text": (el.text or "").strip()})
        oattr = o.attrib if o is not None else {}
        for k, v in el.attrib.items():
            if oattr.get(k) != v:
                rules.append({"op": "attr", "path": p, "name": _unmask(k), "value": v})
        for k in oattr:
            if k not in el.attrib:
                rules.append({"op": "attr", "path": p, "name": _unmask(k), "value": None})
    removed = [p for p in a if p not in b]
    # nur die obersten entfernten Elemente, tiefste zuerst entfernen
    removed = [p for p in removed if not any(p.startswith(q + "/") for q in removed if q != p)]
    # Geschwister von hinten nach vorn: sonst rücken die Nummern nach (phoneService[3] weg, [4] gibt es nicht mehr)
    for p in sorted(reversed(removed), key=lambda x: -x.count("/")):
        rules.append({"op": "del", "path": p})
    return rules


def _steps(path: str) -> list[tuple[str, int]]:
    out = []
    for part in path.split("/")[1:]:
        m = re.match(r"^(.+)\[(\d+)\]$", part)
        out.append((m.group(1), int(m.group(2))) if m else (part, 1))
    return out


def _find(root: ET.Element, path: str, create: bool) -> ET.Element | None:
    el = root
    for tag, n in _steps(path):
        kids = [c for c in el if c.tag == tag]
        if len(kids) >= n:
            el = kids[n - 1]
        elif create:
            new = None
            if len(el) and not (el[-1].tail or "").strip():
                el[-1].tail = "\n"
            for _ in range(n - len(kids)):
                new = ET.SubElement(el, tag)
                new.tail = "\n"
            el = new
        else:
            return None
    return el


def apply_rules(root: ET.Element, rules: list[dict]) -> int:
    """Regeln anwenden; gibt die Zahl der Regeln zurueck, die nicht passten."""
    misses = 0
    for r in rules:
        if r["op"] == "set":
            el = _find(root, r["path"], create=True)
            el.text = r["text"]
        elif r["op"] == "attr":
            el = _find(root, r["path"], create=True)
            key = r["name"].replace(":", NS_MARK)
            if r["value"] is None:
                el.attrib.pop(key, None)
            else:
                el.set(key, r["value"])
        elif r["op"] == "del":
            parent_path, _, _ = r["path"].rpartition("/")
            parent = _find(root, parent_path, create=False) if "/" in parent_path else root
            el = _find(root, r["path"], create=False)
            if parent is not None and el is not None:
                parent.remove(el)
            else:
                misses += 1
    return misses


def patch(text: str, rules: list[dict]) -> tuple[str, int]:
    root = parse(text)
    misses = apply_rules(root, rules)
    return serialize(root, text.lstrip().startswith("<?xml")), misses


def describe(r: dict) -> str:
    short = re.sub(r"\[1\]", "", r["path"]).split("/", 1)[-1]
    if r["op"] == "set":
        return f"{short} = {r['text']!r}"
    if r["op"] == "del":
        return f"{short} entfernen"
    return f"{short} @{r['name']} " + ("entfernen" if r["value"] is None else f"= {r['value']!r}")


# ---------------- Web ----------------
