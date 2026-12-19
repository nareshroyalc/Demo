"""Build the semantic layer: introspect data/demo.db -> YAML (LLM descriptions) -> catalog.json -> vectors/Qdrant -> Neo4j.

    python scripts/build_semantic_layer.py              # reuse YAML if present (human edits kept), re-embed changed docs
    python scripts/build_semantic_layer.py --refresh    # regenerate the YAML with one LLM call (overwrites edits)
    python scripts/build_semantic_layer.py --no-neo4j   # skip the Neo4j sync (in-memory graph is used)
    python scripts/build_semantic_layer.py --ask "which deliveries missed SLA"
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import semantic_layer  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true", help="regenerate YAML descriptions with the LLM")
    ap.add_argument("--no-neo4j", action="store_true", help="skip the Neo4j sync")
    ap.add_argument("--no-llm", action="store_true", help="heuristic descriptions only")
    ap.add_argument("--ask", action="append", default=[], help="print the relevant tables for a question (repeatable)")
    a = ap.parse_args()
    print(json.dumps(semantic_layer.build(refresh=a.refresh, use_llm=not a.no_llm, use_neo4j=not a.no_neo4j), indent=2))
    for q in a.ask:
        r = semantic_layer.find_relevant_tables(q)
        print(f"\nQ: {q}  [{r['retrieval']}, graph={r['graph']}]")
        for t in r["tables"]:
            print(f"  {t['table']:<16} {t['score']:<6} {t['reason']}")
        print("  joins:", "; ".join(r["joins"]) or "-")
    semantic_layer.reset()


if __name__ == "__main__":
    main()
