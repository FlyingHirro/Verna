"""Deterministic text/data operations; no model inference required."""
import base64
import difflib
import hashlib
import json
import math
import random
import re
from urllib.parse import urlsplit, parse_qs
from tools.toolkit_support import schema, prop, result

SCHEMA = schema("text_utils", "JSON validate/pretty-print, Base64, hash, regex, text stats, URL parse, random pick, diff and unit conversion.", {
    "action": prop(enum=["json", "base64_encode", "base64_decode", "hash", "regex_match", "regex_replace", "stats", "url_parse", "random_pick", "diff", "convert"]),
    "text": prop(), "other": prop(description="Second text for diff"), "pattern": prop(),
    "replacement": prop(), "ignore_case": prop("boolean"),
    "algorithm": prop(enum=["md5", "sha1", "sha256", "sha512"]),
    "items": prop("array", items={}), "count": prop("integer"),
    "value": prop("number"), "from_unit": prop(), "to_unit": prop(),
}, ["action"])

# Unit -> (dimension, multiplier to SI/base unit). Case matters: MB != Mb.
UNITS = {}
for dimension, values in {
    "length": {"mm": .001, "cm": .01, "m": 1, "km": 1000, "in": .0254, "ft": .3048, "yd": .9144, "mi": 1609.344},
    "mass": {"mg": .000001, "g": .001, "kg": 1, "t": 1000, "oz": .028349523125, "lb": .45359237},
    "time": {"ms": .001, "s": 1, "min": 60, "h": 3600, "day": 86400, "week": 604800},
    "data": {"bit": .125, "B": 1, "KB": 1000, "MB": 1e6, "GB": 1e9, "TB": 1e12, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4, "Kb": 125, "Mb": 125000, "Gb": 125000000},
}.items():
    UNITS.update({unit: (dimension, factor) for unit, factor in values.items()})


def convert(value, source, target):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("value must be finite")
    temperatures = {"C", "F", "K"}
    if source in temperatures and target in temperatures:
        kelvin = {"C": lambda x: x + 273.15, "F": lambda x: (x - 32) * 5 / 9 + 273.15, "K": lambda x: x}[source](value)
        if kelvin < 0:
            raise ValueError("temperature below absolute zero")
        return {"C": lambda x: x - 273.15, "F": lambda x: (x - 273.15) * 9 / 5 + 32, "K": lambda x: x}[target](kelvin)
    if source not in UNITS or target not in UNITS:
        raise ValueError("Unknown unit. Supported: " + ", ".join([*UNITS, "C", "F", "K"]))
    a, b = UNITS[source], UNITS[target]
    if a[0] != b[0]:
        raise ValueError("incompatible unit dimensions")
    return value * a[1] / b[1]


def run(args):
    action, text = args["action"], str(args.get("text", ""))
    if len(text) > 1_000_000:
        raise ValueError("text limited to 1 million characters")
    if action == "json":
        return json.dumps(json.loads(text, parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x))), ensure_ascii=False, indent=2)
    if action == "base64_encode":
        return base64.b64encode(text.encode()).decode("ascii")
    if action == "base64_decode":
        return base64.b64decode(text, validate=True).decode("utf-8")
    if action == "hash":
        algorithm = args.get("algorithm", "sha256")
        if algorithm not in {"md5", "sha1", "sha256", "sha512"}:
            raise ValueError("unsupported hash algorithm")
        return hashlib.new(algorithm, text.encode()).hexdigest()
    if action.startswith("regex_"):
        import regex  # timeout prevents catastrophic backtracking
        pattern = regex.compile(args["pattern"], regex.I if args.get("ignore_case") else 0)
        if action == "regex_replace":
            return pattern.sub(args.get("replacement", ""), text, timeout=2)
        matches = []
        for m in pattern.finditer(text, timeout=2):
            matches.append({"text": m.group(), "span": m.span(), "groups": m.groups()})
            if len(matches) >= 1000:
                break
        return result(matches)
    if action == "stats":
        return result({"chars": len(text), "words": len(re.findall(r"\b\w+\b", text)), "lines": len(text.splitlines()), "sentences": len([x for x in re.split(r"[.!?]+(?:\s+|$)", text) if x.strip()])})
    if action == "url_parse":
        u = urlsplit(text)
        return result({"scheme": u.scheme, "host": u.hostname, "port": u.port, "path": u.path, "query": parse_qs(u.query, keep_blank_values=True), "fragment": u.fragment})
    if action == "random_pick":
        return result(random.SystemRandom().sample(args["items"], int(args.get("count", 1))))
    if action == "diff":
        other = str(args.get("other", ""))
        if len(text) + len(other) > 100_000:
            raise ValueError("diff limited to 100000 characters")
        return "".join(difflib.unified_diff(text.splitlines(True), other.splitlines(True), fromfile="before", tofile="after")) or "Texts are identical."
    if action == "convert":
        return result({"value": convert(args["value"], args["from_unit"], args["to_unit"]), "unit": args["to_unit"]})
    raise ValueError("unknown action")
