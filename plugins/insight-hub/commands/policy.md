---
description: Search the Insight Hub policy documents and answer with page citations
argument-hint: <question>
allowed-tools: mcp__plugin_insight-hub_insight-hub__search_docs, mcp__plugin_insight-hub_insight-hub__list_documents, mcp__plugin_insight-hub_insight-hub__get_document_page
---

Policy question: $ARGUMENTS

Follow the docs-research skill: call `search_docs` with a focused query, open pages with `get_document_page` when a table or clause is partial, and follow cross-references between policies. State the rule first, then conditions and exceptions (including tier differences), quote numbers exactly, and cite every claim as [Title, p.N]. If the documents do not say, state that instead of guessing.
