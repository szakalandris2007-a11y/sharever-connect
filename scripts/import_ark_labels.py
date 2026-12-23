"""Write assets/ark-catalog-labels-v1.json from the website's generated catalog (src/lib/ark/catalog.data.ts).

ark-studio-v2.json keeps what the server checks (key, type, file, section, default); this file adds what a person
reads: each setting's label, category and tier (quick / all / advanced), the quick sliders' suggested range, and each
launch switch's label. The website's Help lines are the wiki's text, which can't go into GPL source: they are left out,
and Connect's own are in ark-catalog-overrides-v1.json. Matched by key; tests/test_ark_catalog.py checks that the two
files name the same 363 settings and 17 switches.

    python scripts/import_ark_labels.py path/to/catalog.data.ts
"""
import argparse
import json
import re
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent.parent / "sharever_connect" / "assets" / "ark-catalog-labels-v1.json"
SETTING = ("label", "category", "tier", "suggested", "engineRange")


def project(text):
    rows = [json.loads(line.strip().removesuffix(",")) for line in text.splitlines() if line.startswith('  {"')]
    source = re.search(r'ARK_SOURCE = \{ url: "([^"]+)", retrieved: "([^"]+)" \}', text)
    return {
        "labelsVersion": 1,
        "source": {"url": source[1], "retrieved": source[2],
                   "use": "Reference for setting names, defaults and ranges. No text is taken from it."} if source else {},
        "settings": {row["key"]: {name: row[name] for name in SETTING if name in row} for row in rows if "key" in row},
        "launchFlags": {row["flag"]: {"label": row.get("label", "")}
                        for row in rows if "flag" in row},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog_data", type=Path)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    data = project(args.catalog_data.read_text(encoding="utf-8"))
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(data['settings'])} settings, {len(data['launchFlags'])} launch switches -> {args.output.name}")


if __name__ == "__main__":
    main()
