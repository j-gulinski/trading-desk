# Working on Trading Desk

## Scope

Agree one small slice, implement and verify it, then let the owner review. Do not turn
examples into extra requirements. Do not commit or push unless asked.

This file contains agent instructions, not a second project guide.

## Documentation

README.md and docs/ describe the project as it is now, for a developer new to it:

- README.md: what the desk is, how to run it, its services and how data flows between them.
- docs/architecture.md: significant design decisions and why they were made.
- docs/api.md: the HTTP and stream contract.
- docs/data-model.md: the Mermaid schema, consistent with the ORM, and the migrations.

Update the affected page in the same slice as the behavior or setup change. Do not write change
history, assignment references, deviation notes, phase reports, roadmaps, workshop plans or
collections of scenario files; report how a change meets an assignment to the owner instead.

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
