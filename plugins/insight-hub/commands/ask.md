---
description: Answer a question from Insight Hub using the database and/or the policy documents, with sources
argument-hint: <question>
allowed-tools: mcp__plugin_insight-hub_insight-hub__find_relevant_tables, mcp__plugin_insight-hub_insight-hub__list_tables, mcp__plugin_insight-hub_insight-hub__describe_table, mcp__plugin_insight-hub_insight-hub__run_sql, mcp__plugin_insight-hub_insight-hub__search_docs, mcp__plugin_insight-hub_insight-hub__list_documents, mcp__plugin_insight-hub_insight-hub__get_document_page
---

Answer this question with Insight Hub: $ARGUMENTS

1. Decide what it needs: facts from the database, a policy rule, or both.
2. For data, call `find_relevant_tables` with the question first, then `describe_table` for the tables you will use (never guess column names), then ONE read-only SELECT with `run_sql`.
3. For rules, call `search_docs`; use `get_document_page` when a passage is cut off or cross-references another section.
4. If it needs both, get the rule first, then encode its thresholds in the SQL (see the docs-plus-data skill).
5. Answer first, then a small table of the key numbers, then the filters/assumptions used. Cite every policy claim as [Title, p.N] and name the tables queried.
6. If a tool says access is denied or a table/column is not available, say so plainly: that is the user's role limit, not an error to work around.
