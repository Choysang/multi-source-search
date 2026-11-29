"""Optional public-network smoke checks. No credentials or external writes."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "scripts" / "retrieve.py"


def call(state, *args):
    command = [sys.executable, "-B", "-X", "utf8", str(ENTRY), "--run-state", str(state), *args]
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
    data = json.loads(process.stdout)
    if process.returncode:
        raise RuntimeError(f"CLI failed: {data.get('status')}")
    if "results" in data:
        data = data["results"][0]
    return data


def main():
    check = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ENTRY), "profile"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    profile = json.loads(check.stdout)
    if check.returncode or profile.get("network") != "international":
        print(json.dumps({"status": "setup_required", "error": "Live checks use international sources; select international mode first"}))
        return 2
    summaries = []
    plans = [
        ("github", "repo:python/cpython asyncio", "issues", "comments", True),
        ("hacker_news", "Python asyncio", None, "comments", True),
        ("stack_exchange", "Python asyncio", "questions", "answers", True),
        ("mediawiki", "Python programming language", "pages", None, True),
    ]
    with tempfile.TemporaryDirectory(prefix="mss-live-") as directory:
        for source, query, kind, relation, once in plans:
            state = Path(directory) / f"{source}.json"
            args = ["search", query, "--sources", source, "--limit", "2"]
            if kind:
                args += ["--kind", kind]
            if once:
                args += ["--once"]
            search = call(state, *args)
            record = {"source": source, "search": search.get("status"), "search_count": search.get("retrieved_count"),
                      "read": None, "expand": None, "has_more": search.get("has_more")}
            if search.get("status") == "ok" and search.get("items"):
                target = search["items"][0].get("url")
                if target:
                    read_args = ["read", target, "--source", source] + (["--once"] if once else [])
                    read = call(state, *read_args)
                    record["read"] = read.get("status")
                    if relation:
                        expansion = call(state, "expand", target, "--source", source, "--relation", relation, "--limit", "2", "--once")
                        record["expand"] = expansion.get("status")
                        record["expand_count"] = expansion.get("retrieved_count")
            summaries.append(record)
        state = Path(directory) / "world_bank.json"
        series = call(state, "query", "NY.GDP.PCAP.CD", "--source", "world_bank", "--country", "PHL",
                      "--start-year", "2020", "--end-year", "2022", "--limit", "3", "--once")
        summaries.append({"source": "world_bank", "query": series.get("status"), "count": series.get("retrieved_count")})
    print(json.dumps(summaries, ensure_ascii=False, indent=2))
    return int(any((row.get("query") != "ok" if "query" in row else
                    row.get("search") != "ok" or row.get("read") not in {"ok", None} or row.get("expand") not in {"ok", "partial", None})
                   for row in summaries))


if __name__ == "__main__":
    sys.exit(main())
