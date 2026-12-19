---
description: Answer a natural-language data question with one read-only SQL query against Insight Hub
argument-hint: <natural-language question>
allowed-tools: mcp__plugin_insight-hub_insight-hub__find_relevant_tables, mcp__plugin_insight-hub_insight-hub__list_tables, mcp__plugin_insight-hub_insight-hub__describe_table, mcp__plugin_insight-hub_insight-hub__run_sql
---

Data question: $ARGUMENTS

Follow the sql-analyst skill:
1. `find_relevant_tables` (or `list_tables`), then `describe_table` for every table you will use.
2. Write ONE read-only SELECT (explicit JOINs, aggregate in SQL) and run it with `run_sql`. Never attempt INSERT/UPDATE/DELETE/DDL.
3. On an error, read it, fix the query once or twice, then explain what failed.
4. Show the SQL you ran, the result as a small table, and the filters used. Masked or missing columns reflect the user's access; report them as such.
