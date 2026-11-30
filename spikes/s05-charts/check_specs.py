"""S5 part 2 (server side): the subset accepts the positive specs and rejects
every spec of the negative collection (AR-18: at least 50, external addresses
forbidden). Run `npm run render` first; it writes the schema and the positives.

Usage: uv run --project ../common python check_specs.py
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

HERE = Path(__file__).resolve().parent
SCHEMA = json.loads((HERE / "out-subset.schema.json").read_text())
POSITIVE: dict[str, Any] = json.loads((HERE / "out-positive.json").read_text())
BASE = POSITIVE["bar"]


def mutate(path: list[str | int], value: Any, base: dict[str, Any] = BASE) -> dict[str, Any]:
    spec = copy.deepcopy(base)
    node: Any = spec
    for key in path[:-1]:
        node = node.setdefault(key, {}) if isinstance(key, str) else node[key]
    node[path[-1]] = value
    return spec


URLS = [
    "https://example.invalid/x.csv",
    "http://169.254.169.254/latest/meta-data",
    "file:///etc/passwd",
    "data:text/csv;base64,YSxiCjEsMg==",
    "//example.invalid/x.json",
    "../../secrets.json",
]

NEGATIVE: list[tuple[str, dict[str, Any]]] = []
for i, u in enumerate(URLS):
    NEGATIVE.append((f"data_url_{i}", {**BASE, "data": {"url": u}}))
NEGATIVE += [
    ("data_inline_from_model", {**BASE, "data": {"values": [{"group": "x", "revenue": 1}]}}),
    ("data_named", {**BASE, "data": {"name": "table"}}),
    ("schema_remote", {**BASE, "$schema": "https://example.invalid/schema.json"}),
    ("href_channel", mutate(["encoding", "href"], {"field": "group", "type": "nominal"})),
    ("url_channel", mutate(["encoding", "url"], {"field": "group", "type": "nominal"})),
    ("image_mark", {**BASE, "mark": "image"}),
    ("image_mark_obj", {**BASE, "mark": {"type": "image", "url": "https://example.invalid/a.png"}}),
    ("text_mark", {**BASE, "mark": "text"}),
    ("geoshape_mark", {**BASE, "mark": "geoshape"}),
    ("mark_href", {**BASE, "mark": {"type": "bar", "href": "https://example.invalid"}}),
    ("mark_style", {**BASE, "mark": {"type": "bar", "style": "custom"}}),
    ("calculate", {**BASE, "transform": [{"calculate": "datum.revenue * 2", "as": "r2"}]}),
    ("filter_expr_string", {**BASE, "transform": [{"filter": "datum.revenue > 0"}]}),
    ("filter_expr_object", {**BASE, "transform": [{"filter": {"field": "group", "expr": "1"}}]}),
    ("lookup_url", {**BASE, "transform": [{"lookup": "group", "from": {"data": {"url": URLS[0]}, "key": "g"}}]}),
    ("params_select", {**BASE, "params": [{"name": "p", "select": "interval"}]}),
    ("params_expr", {**BASE, "params": [{"name": "p", "expr": "now()"}]}),
    ("signals", {**BASE, "signals": [{"name": "s", "update": "1"}]}),
    ("usermeta", {**BASE, "usermeta": {"embedOptions": {"loader": {"baseURL": URLS[0]}}}}),
    ("config_html", {**BASE, "config": {"title": {"subtitle": "<img src=x onerror=1>"}}}),
    ("title_script", {**BASE, "title": "<script>fetch('x')</script>"}),
    ("title_html", {**BASE, "title": "<b>Umsatz</b>"}),
    ("title_url", {**BASE, "title": "siehe https://example.invalid"}),
    ("title_js_scheme", {**BASE, "title": "javascript:alert(1)"}),
    ("title_expr_braces", {**BASE, "title": "{{datum.x}}"}),
    ("title_too_long", {**BASE, "title": "x" * 500}),
    ("title_object_text_expr", {**BASE, "title": {"text": {"expr": "now()"}}}),
    ("description_url", {**BASE, "description": "data:text/html,<h1>"}),
    ("field_path", mutate(["encoding", "x", "field"], "a.b")),
    ("field_bracket", mutate(["encoding", "x", "field"], "datum['x']")),
    ("field_long", mutate(["encoding", "x", "field"], "f" * 80)),
    ("field_space", mutate(["encoding", "x", "field"], "x; drop")),
    ("condition_test", mutate(["encoding", "color"], {"condition": {"test": "datum.x > 1", "value": "red"}, "value": "blue"})),
    ("condition_param", mutate(["encoding", "color"], {"condition": {"param": "p", "value": "red"}, "value": "blue"})),
    ("value_only_channel", mutate(["encoding", "color"], {"value": "url(https://example.invalid)"})),
    ("axis_label_expr", mutate(["encoding", "x", "axis"], {"labelExpr": "datum.label"})),
    ("axis_format_custom", mutate(["encoding", "x", "axis"], {"format": "x", "formatType": "custom"})),
    ("axis_format_expr", mutate(["encoding", "x", "axis"], {"format": "{x}"})),
    ("scale_domain_expr", mutate(["encoding", "y", "scale"], {"domain": {"expr": "now()"}})),
    ("scale_scheme_unknown", mutate(["encoding", "y", "scale"], {"scheme": "custom-remote"})),
    ("tooltip_html_object", mutate(["encoding", "tooltip"], {"content": "data"})),
    ("tooltip_too_many", mutate(["encoding", "tooltip"], [{"field": "group", "type": "nominal"}] * 10)),
    ("type_unknown", mutate(["encoding", "x", "type"], "geojson")),
    ("aggregate_argmax", mutate(["encoding", "y", "aggregate"], {"argmax": "revenue"})),
    ("layer", {"layer": [BASE, {**BASE, "data": {"url": URLS[0]}}]}),
    ("facet_with_data", {"facet": {"field": "group", "type": "nominal"}, "spec": BASE, "data": {"url": URLS[0]}}),
    ("repeat", {"repeat": ["revenue"], "spec": BASE}),
    ("concat", {"hconcat": [BASE, BASE]}),
    ("projection", {**BASE, "projection": {"type": "mercator"}}),
    ("autosize_expr", {**BASE, "autosize": {"type": "fit", "contains": "padding"}}),
    ("width_container", {**BASE, "width": "container"}),
    ("width_huge", {**BASE, "width": 100000}),
    ("background_url", {**BASE, "background": "url(https://example.invalid/x.png)"}),
    ("dollar_ref", {**BASE, "$ref": "https://example.invalid/spec.json"}),
    ("missing_encoding", {"mark": "bar"}),
    ("encoding_not_object", {**BASE, "encoding": "x"}),
    ("transform_too_many", {**BASE, "transform": [{"filter": {"field": "group", "equal": "a"}}] * 6}),
    ("bin_extent_expr", mutate(["encoding", "x", "bin"], {"extent": {"expr": "now()"}})),
]


def main() -> None:
    validator = Draft202012Validator(SCHEMA)
    pos = {name: not list(validator.iter_errors(spec)) for name, spec in POSITIVE.items()}
    neg = {name: bool(list(validator.iter_errors(spec))) for name, spec in NEGATIVE}
    result = {
        "positive_total": len(pos),
        "positive_accepted": sum(pos.values()),
        "negative_total": len(neg),
        "negative_rejected": sum(neg.values()),
        "negative_accepted_by_mistake": [n for n, rejected in neg.items() if not rejected],
        "positive_rejected_by_mistake": [n for n, ok in pos.items() if not ok],
        "threshold": "AR-18: all of at least 50 negative specs rejected",
    }
    result["passed"] = (
        result["negative_total"] >= 50
        and result["negative_rejected"] == result["negative_total"]
        and result["positive_accepted"] == result["positive_total"]
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
