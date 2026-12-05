"""Reproduce the Windows execution catalog from a pinned Sharever Web checkout."""

import argparse
import json
import re
from pathlib import Path

FIELDS = ("key", "file", "section", "type", "repeatable", "documentedDefault", "engineRange", "maps")


def project(source, commit):
    root = source / "src/lib/ark"
    catalog = (root / "catalog.ts").read_text(encoding="utf-8")
    data = (root / "catalog.data.ts").read_text(encoding="utf-8")
    launch = (root / "launch.ts").read_text(encoding="utf-8")
    rows = [json.loads(line.strip().removesuffix(",")) for line in data.splitlines() if line.startswith('  {"')]
    maps = [dict(id=match[1], name=match[2], kind=match[3], seed=int(match[4])) for match in
            re.finditer(r'\{ id: "([^"]+)", name: "([^"]+)", kind: "([^"]+)", seed: (\d+) \}', catalog)]
    branches = re.search(r"export const ARK_BRANCHES = (.*?) as const;", launch)[1]
    return {
        "sourceCommit": commit,
        "catalogVersion": int(re.search(r"ARK_CATALOG_VERSION = (\d+)", catalog)[1]),
        "allowedBranches": re.findall(r'id: "([^"]+)"', branches),
        "maps": maps,
        "launchFlags": [row["flag"] for row in rows if "flag" in row],
        "settings": [{key: row[key] for key in FIELDS if key in row} for row in rows if "key" in row],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("web_checkout", type=Path)
    parser.add_argument("commit_sha")
    parser.add_argument("--output", type=Path, default=Path("sharever_connect/assets/ark-studio-v2.json"))
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}", args.commit_sha):
        parser.error("Provide the complete pinned Sharever Web commit SHA.")
    args.output.write_text(json.dumps(project(args.web_checkout, args.commit_sha), ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")


if __name__ == "__main__":
    main()
