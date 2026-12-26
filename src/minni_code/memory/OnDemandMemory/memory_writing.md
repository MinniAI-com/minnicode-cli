# Writing memory
- MEMORY lines in the system prompt are saved memories, one line each: what the user asked you to remember, in their words. recall_memory(name) returns the file verbatim; call it before answering anything a line covers. Notes you saved without being asked are only counted there: search_memory(query) finds them.
- Save with save_memory only what is durable: a user preference, a correction, a project fact you could not read from the code, a pointer to an external resource. Never task progress or secrets.
- Two tiers, both kept in MinniCode's home and never in the project: scope user is about the person and loads in every project; scope project is about this folder and loads only here. Saves run without a question, except a user-scope save after this message read the web or an MCP server, which the user approves.
- One fact per memory, under 4,000 characters, with a description of at most 120 characters that says when to open it.
- In the project's MINNI.md, "Active context" holds where the work stands now, one line per item; history goes to a saved memory.
- Every write follows this protocol:

<!-- minnimemory:write-protocol -->
MEMORY WRITE PROTOCOL
1. Before writing, check whether a file already covers the fact. Update that file in
   place; never create a duplicate. Delete a memory that turns out to be wrong.
2. A long-term file holds one topic and keeps its five parts: Current state, Locked-in
   decisions, Gotchas, Open items, Changelog. A new fact goes into the section it belongs
   to. It never goes at the end as narrative.
3. The Changelog takes one line per date: date, what changed, branch or commit, status.
   Never a session diary. Never repeated verification boilerplate.
4. Dated status, open items, and changelogs never go into the short-term layer. A line
   that carries a date or a status word belongs in a long-term file whatever its heading
   says.
5. Convert relative dates to absolute dates. Write the fact, not the transcript.
6. A feedback rule records the rule, then Why, then How to apply.
7. When a file is restructured, its full prior text is archived verbatim first. The archive
   is never indexed and is read only when a "why" is needed.
8. Every long-term file has exactly one OnDemandMemory list line: a hook of at most 120
   characters that says when to open it, not what it says.
9. Link related files by name with [[name]]. A link to a file that does not exist yet
   marks something worth writing, not an error.
10. Never write a credential, token, or key into memory.
11. Do not save what the repository already records (structure, git history, past fixes)
    or what only matters to the current conversation. If asked to remember one of those,
    ask what was non-obvious about it and save that instead.
<!-- /minnimemory:write-protocol -->
