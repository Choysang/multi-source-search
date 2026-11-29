#!/usr/bin/env python3
"""Import the supplied design catalog without claiming its routes are implemented."""

import argparse
import json
import re
from pathlib import Path


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    data = json.loads(args.catalog.read_text(encoding="utf-8"))
    domains = data["domain_profiles"]
    index = []
    seen = set()
    for source in data["sources"]:
        source_id = source["id"]
        if not re.fullmatch(r"[a-z0-9_]+", source_id) or source_id in seen:
            raise ValueError(f"Invalid or duplicate source id: {source_id}")
        seen.add(source_id)
        write_json(args.output / "sources" / f"{source_id}.json", source)
        index.append({
            "id": source_id,
            "name": source["name"],
            "region": source["region"],
            "priority": source["priority"],
            "tags": source["tags"],
            "domains": [d["id"] for d in domains if source_id in d["sources"]],
            "documented_actions": sorted({action for route in source["routes"]
                                          for action in route.get("verified_actions", [])}),
        })
    write_json(args.output / "sources" / "index.json", index)
    for domain in domains:
        if not re.fullmatch(r"[a-z0-9_]+", domain["id"]):
            raise ValueError("Invalid domain id")
        write_json(args.output / "domains" / f"{domain['id']}.json", domain)
    metadata = {k: v for k, v in data.items() if k not in {"sources", "domain_profiles"}}
    write_json(args.output / "sources" / "catalog-metadata.json", metadata)
    print(json.dumps({"sources": len(index), "domains": len(domains),
                      "catalog_as_of": data.get("as_of")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
