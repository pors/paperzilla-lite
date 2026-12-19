# Paperzilla Lite

See [the live onboarding notes](TEST_NOTES.md) for reproduction steps, the two-paper brief and remaining usability issues.

## Lessons from the first reader test

- When comparing ranking changes, freeze the edition and keep the original decisions. Count local skips, budget skips, ambiguous papers and classifier rejections separately. A verified quote establishes that a passage exists. Check its meaning and whether the authors ran the experiment.

- Test the distribution from a clean user profile in an unrelated directory. A trusted checkout can hide missing user-level MCP registration and skill installation. Exercise both the SSH shortcut and a skill-free OAuth client.
- Native Codex clients register loopback callbacks without a port and choose a port for each login. Check both new and cached registrations and require the exact chosen callback at token exchange.

- For the initial preview, call `list_papers()` with no date. The local brief date can differ from the arXiv source day. A partial list during `preparing` can omit the last batch.
- A selected outline entry should lead back to the same section and source. Test this with a section beyond the first one.
- Converted PDFs can wrap model versions onto a new line. Check that the outline keeps real subsection numbers and leaves version strings in the body.
- The server can return more matches than a reader wants to see. Changing the requested length or hiding adjacent papers should reuse the existing classifications.
- A remote noninteractive shell can have a different Docker path from the interactive terminal. The test notes include the OrbStack command that worked.
