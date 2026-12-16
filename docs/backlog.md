# Runway backlog

## 1. Make Runway responsible for local builds and tests

Fix this first for unattended Mac builds. While testing a change to where the Runway app gets updates and who can
publish releases, the coding agent’s restricted session blocked the tool that runs the Swift tests. Runway stopped
the ticket before attempting its own local check. The same check could run from Terminal on that Mac.

- Have Runway run the project’s local check against the exact commit under review. It should be able to start the
  check when the agent’s session prevents SwiftPM or the Mac packaging tools from running. Keep agent permissions
  limited.
- Give both reviewers the result for that commit. Show whether the check passed, found a problem in the code, or
  couldn’t run because the build environment was unavailable. A runner problem should leave the code alone on retry.
- Verify the flow with a macOS project that runs Swift tests and a packaging dry run.

## 2. Add per-project model defaults for Claude Code and Codex

Runway currently gets the model from each tool’s settings on the Mac. Give each project a way to choose its
Claude Code and Codex models for builds and reviews.

- Apply the project’s choice whenever Runway starts the corresponding tool. Keep using the tool’s own default
  when the project leaves it unset.
- Show the model in the run details so the owner can tell what ran. If the tool doesn’t report the model it used,
  show the requested model or that the tool supplied the default.
