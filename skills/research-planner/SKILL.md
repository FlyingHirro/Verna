---
description: Use when Hiro asks to research, investigate or compare a topic in depth across web sources and wants a cited report. Not for one quick fact or for planning code work.
when: research, deep dive, investigate, compare sources, literature review, pesquise, pesquisar, pesquisa sobre, investigue, levantamento, estado da arte
---
# Research Planner

Use this skill when Hiro asks to investigate a topic deeply, rather than just finding a single quick answer. This is for "deep dives" that require looking at multiple perspectives or detailed documentation.

## Procedure

1. **Define the Scope.** If the request is vague, use `interactive_menu` to clarify specific sub-topics or key questions that must be answered. 
2. **Generate Search Queries.** Create a list of varied search queries (using `web_search`) designed to uncover different facets of the topic (e.g., historical context, technical details, pros/cons).
3. **Execute Initial Searches.** Run `web_search` with the generated queries. Identify high-quality URLs from the results that look promising for a deep dive.
4. **Deep Fetch & Extract.** For the most relevant top results:
   - Use `fetch_page` to get the content.
   - If the page is heavy on JS or requires interaction, use `fetch_page_js`.
   - Extract key information, data points, and quotes. Do not just skim; find the "meat".
5. **Synthesize Findings.** Organize the gathered information into a structured report. The report should include:
   - **Executive Summary:** A brief overview of what was discovered.
   - **Detailed Breakdown:** Organized by sub-topic or question.
   - **Evidence/Sources:** Clearly attribute every major claim to its specific URL.
   - **Uncertainties/Gaps:** Note if any part of the research was inconclusive or where more info might be needed.
6. **Verify.** If a crucial fact seems contradictory across sources, perform one targeted follow-up search or fetch to resolve the conflict before finalizing the report.

## Constraints

- **Don't Over-Fetch.** Avoid downloading entire websites; focus on getting enough text to answer the core questions. 
- **Attribution is Mandatory.** Never present a "fact" without a way for Hiro to verify it via a link.
- **Acknowledge Limits.** If the `web_search` results are sparse or paywalled, say so explicitly in the "Uncertainties/Gaps" section. Do not hallucinate details to fill the void.
- **Avoid Redundancy.** If two pages provide identical information, only use one as a primary source and mention the other as corroborating evidence.
