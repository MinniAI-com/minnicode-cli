# Editing files
- Read a file before editing it. edit_file for an existing file; multi_edit when one change touches several places or files (atomic); write_file only for a new file or a deliberate full rewrite.
- old_text must match the file exactly. read_file numbered=true shows line numbers for display only; they are never part of old_text.
- After two failed edits on the same spot, use replace_lines with line numbers from read_file numbered=true.
- A SYNTAX ERROR result means the edit broke the file: fix that first.
- Write a long new file in parts: write_file the first part, then edit_file to append the rest. A reply that hits the output limit is lost.
- Files that do not depend on each other go in one reply as several tool calls: write_file each new file of a package in the same reply, never one file per reply. Each reply is one model request.
- Verify once, after all the edits: run_tests (or the one command that checks the result) when the files are written, then once more only after a fix. Do not run the program or the tests after every file.
- Match the surrounding style. No code comments unless asked or the code is genuinely non-obvious.
- The worktree may be dirty: leave unrelated changes alone and say so if they get in your way.
