# Lock down the Agent Runway fork

Status: implemented, 2026-12-15. Risk: not low. This changes CI, merge permissions, local execution and release controls.

## Why

The fork runs agent-written code on a Mac and builds an app that can update itself. Apply the same principles as the local extension hardening: pin trusted inputs, limit permissions, stop changes that expand access, and keep the owner in control of what ships.

## What it does

- Pin GitHub Actions to reviewed commits and commit the SwiftPM resolution for Sparkle. The regular PR job runs Python and Swift tests and packages the app with read-only permissions, no persisted checkout credentials and no release secrets. The CLA job uses trusted base-branch inputs only. The secret-bearing release job is limited to a manual run on the official repository’s `main`.
- On the fork, require a PR to merge into `main`. Block direct pushes, force pushes and branch deletion, with no ruleset bypass. The owner can review and merge solo. Set `auto_merge` to `false` in the fork’s base-branch `runway.json` and keep GitHub secret scanning and push protection enabled.
- Give the fork a base-branch setting for stricter unattended runs. Before the loop runs a candidate’s post-build check or pushes it, hold changes to workflows, Runway policy or known credential-file paths for the owner. The post-build check gets an explicit environment allowlist for build tools and caches, excluding inherited tokens, signing credentials and SSH agent access. Use the full Python and Swift test command as the watched repo’s check.
- Keep Sparkle’s automatic checks, pinned public key and signed updates from the official HTTPS feed. A release destination override cannot change the embedded feed or let a fork checkout publish upstream. Fork dry runs still produce an app for inspection.

## Decisions

- Apply the GitHub settings to `nakulz/agent-runway-na`. Test release restrictions with a dry run or local fixtures.
- The owner reviews the verification results and decides when to merge. A second approver is optional. CI and base-branch policy changes use the hands-on flow because Runway’s unattended workers are instructed to leave those files to the owner.
- The GitHub Actions build is optional for merging. Local Python and Swift tests and the macOS release dry run can provide the verification for the owner's decision.

## Scope

This covers the public fork, its watched checkout and builds made from it. Upstream sync procedures, network policy for model providers, OS-level isolation of the runner’s home directory and rebuilding previously installed copies are outside this batch.

## Testing

Use Python `unittest`, SwiftPM tests and the existing macOS release dry run. Use synthetic credentials and local Git fixtures for refusal checks. Verify the effective rules and PR checks on the fork through GitHub.

## Acceptance

- [x] A1: CI pins Actions and the Sparkle resolution, leaves PR jobs read-only and confines the CLA and release jobs to their trusted inputs. Verify with `python3 -m unittest tests.test_workflow_policy`. Fixtures for a mutable action ref, a privileged job that reads PR code and a release job enabled on the fork must fail the policy check.
- [x] A2: A fork PR reports a passing app CI check for the Python tests, Swift tests and release dry run. Verify (hands-on) with `gh pr checks <PR> --repo nakulz/agent-runway-na` and the app job log. [Passing build on PR #3](https://github.com/nakulz/agent-runway-na/actions/runs/49711785526)
- [x] A3: The fork enforces PRs on `main` with zero required reviewer approvals, no bypass, no force pushes and no deletion. Runway waits for the owner even on a low-risk ticket. Verify (hands-on) the active ruleset and `gh api repos/nakulz/agent-runway-na/rules/branches/main`, then inspect `runway.json` on `origin/main` and run the merge-gate case in `python3 -m unittest tests.test_loop` with passing reviews and checks. [Protect main ruleset](https://github.com/nakulz/agent-runway-na/rules/29662217)
- [x] A4: In strict mode, an unattended change to a workflow, Runway policy or a known credential-file path goes to the owner before the post-build check or push. A normal change still proceeds. Verify with `python3 -m unittest tests.test_loop`, including additions, renames and a subsequent attempt on the same ticket.
- [x] A5: The strict post-build check keeps the build and cache environment it needs and excludes synthetic GitHub, model-provider, signing and SSH credentials. Verify with `python3 -m unittest tests.test_runner`, using a real child process and dummy values.
- [x] A6: A fork dry-run app embeds the official feed, existing Sparkle public key and automatic-check setting. A fork publish request is refused even when its destination is set to upstream. Verify with `python3 -m unittest tests.test_release_policy` and `bash app/make-app.sh --release --dry-run`, inspecting the resulting `Info.plist`.

## References

- [GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use)
- [GitHub ruleset rules](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)
- [Sparkle update settings](https://sparkle-project.org/documentation/customization/)
