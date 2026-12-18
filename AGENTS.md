# Working on Trading Desk

## Scope

Agree one small slice, implement and verify it, then let the owner review. Do not turn
examples into extra requirements. Do not commit or push unless asked.

This file contains agent instructions, not a second project guide.

## Documentation

Write in English for a developer opening the project for the first time. Give each topic
one home and link to it from elsewhere. Keep diagrams with the flow they explain.

- `README.md` introduces the desk, first run and flow across services. Keep the system
  map here. For a service, experiment or reference topic, add a short link under
  **Inside the desk** or **Developer reference**. Keep topic-specific commands, results,
  comparisons and diagrams on the linked page.
- Before adding a page, check the existing guides and their links for the topic's home.
  Update that page and link to it from other relevant guides. Keep benchmark analysis
  in the report. Regenerate only the measurements and check the conclusions against them.
- `docs/benchmarks.md` covers Strategy Service measurements and how to reproduce them.
  `benchmark/README.md` covers the separate server comparison.
- `docs/<service>.md` explains how one service works when it needs a dedicated guide.
  Use `docs/strategy-service.md` as the style reference.
- `docs/architecture.md` explains significant design decisions and their trade-offs.
- `docs/api.md` defines the HTTP and stream contracts.
- `docs/data-model.md` covers migrations and the Mermaid schema. Keep it consistent with the ORM.

### Service guides

- Open with what the service does and who owns its state. Use a diagram when it makes
  the flow easier to follow.
- Trace one common operation from input to visible result. Use numbered steps for
  sequences, short bullets for responsibilities and small tables for rules or states.
- Name the components a reader will encounter in the code. Explain why a choice matters
  with one concrete example, such as two strategies sharing a bar.
- Include persistence, recovery and UI updates where they affect the outcome. Keep rare
  failures, implementation details and endpoint lists out of the main flow.
- Check the description against the code, render diagrams and verify relative links.
  Label any explicitly requested extensions as proposals.

Update the affected page in the same slice as the behavior or setup change. Do not write change
history, assignment references, deviation notes, phase reports, roadmaps, workshop plans or
collections of scenario files. Report how a change meets an assignment to the owner instead.

## Code

- Keep current service boundaries until a concrete change justifies altering them.
- Numerical pricing stays pure: no database, HTTP, service imports or implicit clock reads.
- Keep handlers focused on HTTP, repositories on persistence and operations on orchestration.
- Give each domain rule and supported capability one owner. Remove replaced code and obsolete
  compatibility paths in the same slice.
- Use an ABC when distinct current implementations need shared behavior. Data records can be
  dataclasses; simple operations can remain functions. Avoid generic repositories, automatic
  registration and dependency-injection frameworks.
- Keep related behavior together. Split a file by responsibility, not to meet a line-count target.
- Database transactions have one clear owner. Helpers participating in an operation do not
  commit independently. Convert ORM data inside the session; do not leak ORM objects outside it.
- Use four-space Python indentation and two-space JavaScript indentation. Follow existing names
  and import conventions. Comments should explain a real constraint, without narrating obvious code.
- Read environment variables through desk_runtime.config. Pin external dependencies in
  requirements.txt and declare package dependencies in the relevant pyproject.toml.
- Keep UI copy about market state and available actions. Do not add implementation explanations
  or purpose captions to panels. Financial calculations and lifecycle rules belong in the backend.

## Verification

Use a disposable development database for schema changes; legacy-data preservation is outside
the agreed scope. Do not delete unrelated data or environments.

Run the changed flow through the services and browser. Check invalid/missing/stale inputs,
closed state, restart and relevant concurrent writes. Recompute financial outputs independently.
Check UI fields using their displayed units and inspect normal/narrow layouts. Run Python
compilation and applicable frontend build/lint/dead-code checks. Run `tools/check_stack.py`
against the running stack for read-only health, response shape and stream checks. Keep imports from the old app/shared package
layout absent. Report what passed and what could not be exercised.

Write only the tests an assignment requires, plus focused checks of behavior that is hard to
verify by hand. Adapt an existing test before adding a new one. Do not add documentation or test
scaffolding merely to demonstrate a pattern.
