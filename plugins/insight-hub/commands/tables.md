---
description: List the Insight Hub tables you can access, or find the ones relevant to a question
argument-hint: [question]
allowed-tools: mcp__plugin_insight-hub_insight-hub__find_relevant_tables, mcp__plugin_insight-hub_insight-hub__list_tables, mcp__plugin_insight-hub_insight-hub__describe_table
---

Question (may be empty): $ARGUMENTS

- If the question is empty, call `list_tables` and show a table of name, row count and a one-line description.
- Otherwise call `find_relevant_tables` with the question, then `describe_table` for the top matches, and show each table with its description, the columns that matter for the question, and how the tables join.

Only the tables the user's token may see are returned; do not speculate about others.
