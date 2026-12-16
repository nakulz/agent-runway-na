# ECC and Agent Runway: how each operates

Reviewed on 2026-12-15 against Agent Runway `ec05598` and ECC `bf100d5` (`package.json` version 2.2.3). Both `nakulz/ECC-na` and `affaan-m/ECC` pointed at `bf100d5` on `main` at the time of the review. [ECC snapshot][ecc-snapshot] · [Runway snapshot][runway-snapshot]

ECC provides skills, agents, rules, hooks, memory, and learning across coding harnesses. It also ships local tools for launching worktree sessions, tracking work items, and verifying a declared artifact. Agent Runway pairs interactive shaping skills with a local controller that owns a ticket from dispatch through build, review, and the decision to merge. [ECC README][ecc-readme] · [ECC launcher][ecc-launcher] · [Runway loop][runway-loop]

For the broader setup, see [How the DataCraft tools fit with Agent Runway](#how-the-datacraft-tools-fit-with-agent-runway).

## The short comparison

They are complementary, with overlap in worktrees, session tracking, work items, and verification. Neither is a superset. ECC provides more ways to guide and observe agent sessions. Runway connects the queue, the worker, the evidence, and the GitHub merge decision in one lifecycle.

| | ECC 2.2.3 | Agent Runway |
| --- | --- | --- |
| Job | Improve agent sessions and give operators tools to launch, inspect, track, and verify work | Take approved tickets through build, review, and a coded merge decision |
| Where it lives | Harness adapters and standalone local CLIs, including a browser control pane | Python loop and SQLite, with a Mac app and shaping plugin |
| Unit of work | Session, planned worktree worker, or a local work item | A ticket with Acceptance lines, runs, and a PR when code changes |
| Source of truth | Markdown skills, hook scripts, memory and instinct files, SQLite session and work-item state | `~/.runway/runway.db` for tickets and runs, git for code and specs, GitHub for PR state and checks |
| Who may merge | The consuming repo's own merge workflow. ECC's artifact verifier completes a work item | Runway's auto-merge gate for eligible PRs, or an explicit human decision subject to GitHub rules |
| Learning | Hook observations feed instincts. Operators can evolve them into skills | Repeated stops file a retro ticket. A retro requires a human merge decision |
| Scope | Hundreds of skills and language reviewers, many harnesses | One plugin. Shaping skills plus six vendored Superpowers skills. Claude Code and Codex |

A practical handoff is to use ECC skills while shaping a spec, then file a Runway batch through `file-tickets`. Runway supplies its own build and review prompts. The local harness configuration still matters for what Claude Code or Codex loads. [Runway filing skill][runway-filing] · [Runway worker][runway-worker]

## How ECC operates

### Layers

Shared skills, rules, agents, and hook scripts live in ECC's canonical directories. Each adapter exposes a different subset. The matrix distinguishes native, adapter-backed, instruction-backed, and reference-only support. The Claude Code hook lifecycle below describes one adapter's capabilities. `agent.yaml` is a partial export. [Harness adapter matrix][ecc-matrix] · [Agent manifest][ecc-agent-manifest]

```mermaid
flowchart TB
  subgraph surface [Operator surface]
    CLI[CLI and plugin]
    Pane[Local control pane]
    HUD[HUD and statusline]
    Gates[Release gates and PR checks]
  end
  subgraph adapters [Harness adapters]
    Claude[Claude Code]
    Codex[Codex]
    Cursor[Cursor]
    Others[OpenCode Gemini Zed and others]
  end
  subgraph runtime [Session runtime]
    Skills[Skills loaded on demand]
    Agents[Subagents with their own context]
    Rules[Rules always in context]
    Hooks[Hooks outside the model]
  end
  subgraph memory [Local memory]
    Vault["Memory vault .ecc/memory"]
    Instincts[Instincts with confidence]
  end
  subgraph localTools [Local operator tools]
    Launcher[Plan-based worktree launcher]
    WorkItems[SQLite sessions and work items]
    Verifier[Registered artifact verifier]
  end
  surface --> adapters
  surface --> localTools
  adapters --> runtime
  Launcher --> runtime
  Verifier --> WorkItems
  runtime --> memory
  Hooks --> Instincts
  Skills --> Agents
```

The main session mechanisms have distinct triggers and permissions. [ECC hook reference][ecc-hooks]

| Piece | When it acts | What it is allowed to do |
| --- | --- | --- |
| Skill | When the task matches, or the person invokes it | A workflow: TDD, security review, research |
| Agent | When the session delegates | A scoped worker with its own context and tool list |
| Rule | When the harness loads instructions for the applicable scope | A standing standard. Install the language rules that match the repo |
| Hook | On a harness event, before or after a tool | A script. Exit 2 blocks the tool. Stderr warns. The model does not choose |
| Instinct | Session start, if confidence is high enough | A small learned behavior. Recalled, not executed as policy |
| Memory | When an agent saves or searches | Unreviewed context. It cannot become a rule by itself |

The 2.2.3 README lists 72 agents, 328 skills, and 99 legacy command shims. `skills/` is the canonical workflow surface. [ECC README][ecc-readme]

### Session sequence

A normal feature, as ECC's own instructions describe it. [ECC agent instructions][ecc-agents]

```mermaid
sequenceDiagram
  actor Person
  participant Session as Coding session
  participant Planner as planner agent
  participant TDD as tdd-guide
  participant Hooks
  participant Reviewer as code-reviewer
  participant Vault as Memory vault

  Person->>Session: Ask for a feature
  Session->>Planner: Plan before code
  Planner-->>Person: Plan to confirm or edit
  Session->>TDD: RED then GREEN then refactor
  TDD->>Hooks: Each edit and shell call
  Hooks-->>TDD: Block or warn
  Session->>Reviewer: Fresh-context review of what was just written
  Reviewer-->>Session: Findings
  Session->>Vault: Optional handoff or lesson, trust unreviewed
  Session->>Person: Commit and PR
```

The TDD trail ECC wants is evidence, not only code: the plan, a failing test, a passing test, review findings, then build, lint, types, and tests. Coverage target in the agent instructions is 80%, with unit, integration, and end-to-end tests named as required. That target is a prompt rule, not a gate Runway-style code enforces.

### Hook lifecycle

The Claude Code harness calls these hooks on matching events. [ECC hook reference][ecc-hooks]

```mermaid
sequenceDiagram
  participant Person
  participant Harness
  participant Pre as PreToolUse
  participant Tool
  participant Post as PostToolUse
  participant Stop

  Person->>Harness: Prompt
  Note over Harness: UserPromptSubmit can inject context
  Harness->>Pre: Chosen tool and input
  alt exit 2
    Pre-->>Harness: Block the tool
  else exit 0
    Pre-->>Harness: Warn on stderr or allow
    Harness->>Tool: Run the tool
    Tool->>Post: Result
    Post-->>Harness: Format, typecheck, or warn
  end
  Harness->>Stop: After the response
  Note over Stop: Summary, cost marker, pattern extraction
```

Profiles are `minimal`, `standard` (default), and `strict`. `ECC_DISABLED_HOOKS` turns off named hook ids. Session boundaries:

| Event | What the hook is for |
| --- | --- |
| SessionStart | Load prior context, detect the package manager, surface open Plan Canvas reviews, inject a capped set of instincts |
| UserPromptSubmit | Prompt rules. The context gate is advisory unless `ECC_CONTEXT_GATE_MODE=enforce` |
| PreToolUse | Block or warn before the tool. Dev servers outside tmux, commit quality, secrets |
| PostToolUse | Quality, format, typecheck, PR logging |
| PreCompact | Save state before the harness compacts context |
| Stop | Session summary, pattern extraction, cost marker |
| SessionEnd | Marker and cleanup |

Observation for learning uses PreToolUse and PostToolUse, which the continuous-learning skill treats as reliable. The older v1 path waited for Stop.

### Instinct state machine

An instinct is one trigger, one action, a domain tag, evidence, a scope (`project` or `global`), and a confidence from 0.3 (tentative) to 0.9 (near certain). Project scope is the default so a React habit does not leak into a Python repo. Project id prefers `CLAUDE_PROJECT_DIR`, then a hash of `origin`, then the repo path.

Storage sits outside `~/.claude` (`$XDG_DATA_HOME/ecc-homunculus` or `~/.local/share/ecc-homunculus`) so Claude Code's sensitive-path guard does not block the observer. A background Haiku agent reads observations with a restricted tool boundary. On an older CLI, or an unsafe instincts path, observations are kept and analysis is skipped.

By default, Claude Code's SessionStart hook injects up to six instincts at or above confidence 0.7, ranked by confidence plus project and stack relevance. The cap and confidence floor are configurable. [SessionStart implementation][ecc-session-start] · [Continuous learning skill][ecc-learning]

```mermaid
stateDiagram-v2
  [*] --> Observed: PreToolUse or PostToolUse
  Observed --> InstinctProject: Repeated correction, fix, or workflow
  Observed --> InstinctGlobal: No project, or pattern seen in 2 or more projects
  InstinctProject --> Injected: SessionStart and eligible by confidence and rank
  InstinctGlobal --> Injected: SessionStart and eligible by confidence and rank
  InstinctProject --> InstinctGlobal: Batch promotion uses two projects and average confidence at least 0.8
  InstinctProject --> Clustered: evolve groups related instincts
  InstinctGlobal --> Clustered: evolve groups related instincts
  Clustered --> SkillOrAgent: Operator requests generation of drafts
```

`/instinct-status` inspects the library, and `/instinct-export` and `/instinct-import` share it. An operator can promote a single instinct or run batch promotion, which looks for the same instinct in at least two projects with average confidence of 0.8 or higher. Eligible instincts can influence the next session as recalled context. `prune` cleans up expired pending instincts. [Continuous learning skill][ecc-learning] · [Instinct CLI][ecc-instinct-cli]

### Memory vault states

Markdown files are the copy that counts. A CLI (`ecc memory`) and an optional local MCP server read and write the same documents. Project and team memories live in `<repo>/.ecc/memory/`. User memories live in `~/.ecc/memory/`. Kinds include contexts, decisions, facts, handoffs, lessons, notes, preferences, and runbooks.

Writes are create-only. A new document may link to an older id. The tool does not overwrite an id. Every tool-written entry is `trust: "unreviewed"` and `status: "active"`. Search returns active entries. A direct read can still show a superseded one. The runtime has no promotion tool: a person copies accepted knowledge into a repo rule, decision record, or runbook. The vault entry's trust field stays unreviewed.

```mermaid
stateDiagram-v2
  [*] --> ActiveUnreviewed: memory save or handoff
  ActiveUnreviewed --> Superseded: Person marks it after a newer linked memory
  note right of ActiveUnreviewed: A person can copy accepted knowledge into a governed doc
  note right of Superseded: Direct read works while search omits the entry
```

Project scope gets a fail-closed `.gitignore`. Team scope is meant to be read by a person before commit, and a committed entry is still unreviewed context. User scope is recalled only when asked. Known credential shapes are rejected before write. That scan is a backstop, not a secret classifier.

Handoff across harnesses uses a document with `source_harness` and `target_harnesses`. The original vault entry stays unreviewed when someone promotes a claim into a governed document. [Memory vault design][ecc-memory]

### Local orchestration and work items

ECC's worktree launcher takes a JSON plan, previews it by default, and can create Git worktrees, write task and handoff files, and start worker panes in tmux on request. Session adapters expose portable snapshots. The local control pane and work-items CLI can track and claim items in SQLite, and the CLI can import GitHub issues and PRs. These tools let an operator compose a workflow from a plan, a tracked item, and an existing session. Runway's controller takes a queued ticket through those steps on its own. [ECC launcher][ecc-launcher] · [ECC worktree implementation][ecc-worktrees] · [Session adapter contract][ecc-adapters] · [Progress sync contract][ecc-progress] · [ECC control pane][ecc-pane]

### Work-item verification

An ECC work item can opt into verification when it is created. Its contract binds a registered validator and an artifact to the task. An owner claims the item for an existing session, then explicitly verifies it. External queues can consume the result, and ECC stores it locally. [Verified work-item outcomes][ecc-verification]

```mermaid
stateDiagram-v2
  [*] --> Open: Register with a verifier and an artifact
  Open --> Running: Claim for an owner and a session
  Running --> Done: Verify succeeds
  Running --> Blocked: Verify fails or reports unknown
  Blocked --> Done: Repair and verify successfully
  Done --> Blocked: Completion recheck fails or reports unknown
  Done --> Done: Default close recheck succeeds
```

Each attempt stores hashes for the verifier, contract, task, and artifact when available, with an outcome of `success`, `failure`, or `unknown`. A completion update such as `close` requires a prior success for the same task, owner, and session, and checks the current artifact again. The registered validator in this version checks ECC's harness-adapter documentation matrix. The receipts are local records. [Verified work-item outcomes][ecc-verification] · [Verifier implementation][ecc-verifier]

### Self-improving loop, as architecture

The 2.0 reference architecture proposes five steps for improving the harness. The checked-in evaluator prototype is read-only and emits a trace, report, candidate playbook, and verifier result. The diagram shows the proposed promotion and rollback path. [ECC 2.0 reference architecture][ecc-architecture]

```mermaid
flowchart LR
  Observe[Observation and traces] --> Propose[Proposal as trace plus artifact]
  Propose --> Verify[Verifier on a scenario spec]
  Verify --> Promote[Promote a playbook]
  Verify --> Reject[Reject a bad proposal]
  Promote --> Rollback[Rollback if blast radius grows]
```

The platform value loop around that (skill pack, gated product API, sanitized patterns back into ECC) is a distribution thesis. It is not required to use the plugin.

### Where the local workflows end

ECC can launch workers from an explicit plan and verify an artifact on a claimed work item. The control pane displays local sessions and work items and supports work-item actions. These paths end at launch, tracking, or verification. The Runway loop additionally turns a successful build into a draft PR, collects code and function evidence for its head, and makes an auto-merge decision. [ECC launcher][ecc-launcher] · [ECC work-item CLI][ecc-work-items] · [ECC control pane][ecc-pane] · [Runway loop][runway-loop]

## How Agent Runway operates

### Layers

```mermaid
flowchart TB
  subgraph person [Person's session]
    Map[map]
    Grill[grill]
    Proto[prototype]
    Spec[spec]
    File[file-tickets on typed go]
    Hands[hands-on]
    Take[take-back]
  end
  subgraph control [Local controller]
    DB["SQLite ~/.runway/runway.db"]
    Loop[Python loop while the app is open]
    Gate[Merge gate in code]
    App[Mac app reads status JSON]
  end
  subgraph worker [Unattended run]
    WT[Git worktree in tmux]
    Build[claude -p or codex exec]
    Check[Repo check command]
    Rev[Two fresh review sessions]
  end
  person --> DB
  App --> DB
  Loop --> DB
  Loop --> worker
  Gate --> DB
```

The Mac app draws from `runway status --json` and starts `runway loop` as a child process. Each tick settles finished runs, reevaluates merge candidates, files due retros, and dispatches work when slots allow. Existing tmux sessions can keep running after the app quits. [Mac app CLI bridge][runway-app] · [Runway loop][runway-loop] · [Local runner][runway-runner]

Shaping skills (`map`, `grill`, `prototype`, `spec`) are for the person's session. They are inspired by Matt Pocock's skills and written so the output can become tickets. `hands-on` uses six MIT skills from Superpowers: `writing-plans`, `subagent-driven-development`, `executing-plans`, `test-driven-development`, `systematic-debugging`, `verification-before-completion`.

### Shaping sequence

```mermaid
sequenceDiagram
  actor Person
  participant Session as Normal session
  participant Repo as docs/specs
  participant CLI as runway file

  Person->>Session: Foggy work
  Session->>Session: map then one or two decisions
  Session->>Session: grill the open question
  opt Seeing settles it
    Session->>Session: prototype, then throw it away
  end
  Session->>Repo: spec with risk and Acceptance
  Session->>Person: Runway or build here?
  alt the person types go for Runway
    Session->>CLI: File the batch
  else runway no
    Session->>Session: Plan and build in this session
  end
```

`map` holds decisions, then each chunk can get a spec with Acceptance lines for the later reviewer. The filing skill requires a one-line reason for `low` risk and treats auth, payments, data migrations, CI, and secrets as `not low`. [Runway filing skill][runway-filing]

`file-tickets` suggests two to five tickets per batch, splits out hands-on work, and asks for a typed go for that batch. This approval lives in the interactive skill. The CLI validates ticket data, and the loop can file retros directly. [Runway filing skill][runway-filing] · [Ticket validation][runway-tickets] · [Retro filing][runway-retro]

### Ticket state machine

Board columns are derived. The database state is the real one.

| State | Column | Who moves it |
| --- | --- | --- |
| `queued` | Up next | Loop, when a slot is free, dependencies are done or dropped, and there is no active path overlap |
| `hands_on` | Up next | The person, in their session. The loop never starts it |
| `building` | Running | Worker session produces an outcome, then the loop settles it |
| `checking` | Running | Loop, after the worker says done: commit, then the repo check |
| `reviewing` | Running | Fresh code and function reviews for unattended work. A hands-on submission supplies the function verdict |
| `merging` | Running | Gate |
| `needs_you` | Needs you | One question, two labels |
| `taken` | Needs you | Person took the branch back. The old session is not resumed |
| `done` | Done | Gate merged, person merged, or person marked done |
| `dropped` | Done | Person dropped it |

```mermaid
stateDiagram-v2
  [*] --> queued: file or a fix pass
  [*] --> hands_on: Acceptance needs a person
  queued --> building: free slot and not blocked and not overlapping
  building --> checking: worker outcome done and a commit exists
  building --> queued: build failed and a fix pass is left
  building --> queued: usage limit and the fix pass is kept
  building --> needs_you: worker question or second failure
  checking --> reviewing: check passed and the PR is open
  checking --> queued: check failed and a fix pass is left
  checking --> needs_you: check failed twice
  reviewing --> merging: both reviews pass on this SHA
  reviewing --> queued: one review fails and a fix pass is left
  reviewing --> needs_you: review fails twice
  reviewing --> hands_on: review failed on a hands-on ticket
  merging --> done: gate merges
  merging --> needs_you: gate refuses
  merging --> merging: checks pending or within startup grace
  needs_you --> queued: answer the question or retry unattended work
  needs_you --> done: person merges
  needs_you --> dropped: Drop it or No
  queued --> taken: take
  building --> taken: take
  checking --> taken: take
  reviewing --> taken: take
  merging --> taken: take
  needs_you --> taken: take
  taken --> queued: give starts over from the person's commits
  taken --> done: person says done
  taken --> dropped: drop
  hands_on --> reviewing: person's submission records function pass
  hands_on --> done: person confirms there was no code change
  done --> [*]
  dropped --> [*]
```

An unattended build, check, or review failure gets one automatic fix pass per ticket. A usage limit rests the engine and leaves the retry budget intact. A limited build returns to `queued`, while a limited review can be dispatched again from `reviewing`. The loop stops live sessions that exceed 60 minutes. [Runway loop][runway-loop]

Repo states on the menu bar are separate: `running`, `idle`, `needs_you`, `paused`, `off`.

### Build, review, and gate sequence

This is the successful unattended path. The review sessions can overlap when slots are available. [Runway loop][runway-loop] · [GitHub operations][runway-github]

```mermaid
sequenceDiagram
  participant Controller as Loop
  participant Worker as Headless worker
  participant Git
  participant RepoCheck as Repo check
  participant GH as GitHub
  participant Code as Code review
  participant Fn as Function review
  participant Gate

  Controller->>Worker: Fresh worktree with the ticket body and Acceptance
  Worker-->>Controller: outcome.json is done
  Controller->>Git: Commit the changes
  opt Configured repo check
    Controller->>RepoCheck: Run the check in the worktree
    RepoCheck-->>Controller: Check passes
  end
  Controller->>Git: Push the branch
  Controller->>GH: Open a draft PR if needed
  par Code review when a slot opens
    Controller->>Code: Review this SHA in a fresh session
  and Function review when a slot opens
    Controller->>Fn: Run the check and walk each Acceptance line
  end
  Code-->>Controller: pass or fail and may raise risk
  Fn-->>Controller: pass or fail per line
  Controller->>Gate: risk and both verdicts and the SHA and checks and paths
  alt auto-merge policy permits and checks qualify
    Gate->>GH: Mark ready and merge with a head match
  else eligible and checks pending or starting
    Gate-->>Controller: Stay in merging
  else the gate refuses
    Gate->>Controller: needs_you with Merge or No
  end
```

The auto-merge path combines local review records with current GitHub PR and check state. It requires an open PR and all of the following. [Merge gate][runway-gate] · [GitHub operations][runway-github]

- ticket risk is `low`, as set at filing or carried forward by the reviewers. A reviewer can raise it to `not_low`
- passing code and function verdicts recorded against the current PR head
- at least one GitHub check, with `SUCCESS`, `SKIPPED`, and `NEUTRAL` accepted. Pending checks wait when the PR otherwise qualifies. Missing checks get a five-minute startup grace after the last push
- no changed path matches the sensitive patterns (auth, payments, billing, migrations, SQL, CI, Docker, `runway.json`, plus the repo's own list)
- the ticket is not a retro
- the base branch's `runway.json` has not set `auto_merge` to false

With two engines, the code review prefers the one that did not build. With one available engine, fresh sessions on it count for both. The controller pins the review worktree to the stored commit. The gate compares the full stored SHA to the PR head, and GitHub receives the head-match argument at merge time. An explicit human merge uses a separate CLI path, subject to GitHub's rules. [Runway loop][runway-loop] · [GitHub operations][runway-github] · [Human decisions][runway-actions]

Hands-on tickets start with the person. When they submit commits, Runway runs the configured check, pushes, and records their go as the function verdict for that head. A fresh code review and the same gate follow. A failed review sends the ticket back to the person. Work with no code changes can close with `--no-code`. [Hands-on completion][runway-take] · [Runway loop][runway-loop]

### Overlap, capacity, and retros

The loop will not start a queued ticket that touches the same paths as a running ticket in that repo, or a hands-on ticket whose worktree is open. Empty `touches` means it might touch anything, unless the repo opts into `parallel_without_touches`.

A runner can be held for memory, CPU, or disk. "Start anyway" skips that capacity check once. This revision dispatches to This Mac. SSH Macs and cloud runners appear in the product design and types as future execution targets. [Runway loop][runway-loop] · [Runway README][runway-readme]

By default, a shared stop reason across three distinct tickets in one repo within seven days triggers a retro ticket. The threshold is configurable. The loop skips repeat retros for the same reason in that window and excludes risk-only stops and take-backs. A person can also file one via `runway retro`. A retro investigates the failures and proposes a fix in a PR, with `not_low` risk and a human merge decision. [Retro filing][runway-retro] · [Merge gate][runway-gate]

### Take-back

`runway take` stops active runs, preserves the working branch and worktree, and marks an unattended ticket `taken`. The person works in a normal session. `give` pushes their commits and requeues a fresh build from that branch. Runway checks the resulting commit and reruns reviews if the build succeeds. `done` can merge an existing PR on the person's behalf, and `drop` closes the ticket. [Take-back implementation][runway-take] · [Runway loop][runway-loop]

## Same ideas, different machines

| Idea | In ECC | In Runway |
| --- | --- | --- |
| Plan before code | `planner` agent, `/plan`, Plan Canvas | `map`, `grill`, `spec` in the person's session. The worker executes the ticket |
| Test first | `tdd-workflow` skill and `tdd-guide` agent, 80% rule in the prompt | `test-driven-development` when building by hand. The unattended worker is told to satisfy Acceptance, and the check command is the proof |
| Fresh review | A subagent with its own context, still inside the same harness session family | Two processes, empty of the builder's transcript, pinned to the SHA |
| Evidence | Work-item attempts store validator, task, and artifact digests with outcomes | Run records store prompts, agent logs, outcomes, verdicts, and transcripts when available. A failed controller check contributes an output excerpt |
| Worktrees | Plan-based tmux launcher plus separate lifecycle inspection and cleanup | Fresh worktree for each build and detached worktrees for review |
| Long-running processes | Claude Code hook guards some dev-server commands. The launcher can start worker panes in tmux | The worker itself runs inside tmux so closing the app does not kill it |
| Learning from failure | Instinct confidence, then `/evolve` | Stop reasons. At a threshold, a retro PR |
| Memory across sessions | Vault handoff plus SessionStart injection | The database and the run record. Reviewers do not read the builder's session |
| Risk | Hook profiles and AgentShield scan the harness | Risk on the ticket, monotonic, plus a path denylist in the gate |
| Dispatch | Operator launches the workers defined in a plan. Work items can also be claimed explicitly | Loop selects eligible tickets based on dependencies, overlap, slots, capacity, and engine availability |
| Many machines | Session adapters normalize status from different local harnesses | This Mac executes in the reviewed revision. SSH and cloud execution are planned |
| Human approval | Operator controls memory promotion and explicit work-item claims | Typed go in the filing skill. Auto-merge policy or an explicit human decision for the PR |

[ECC launcher][ecc-launcher] · [Worktree lifecycle tools][ecc-lifecycle] · [Verified work-item outcomes][ecc-verification] · [Runway loop][runway-loop] · [Local runner][runway-runner]

## What is worth bringing into Agent Runway

The first improvement I would make is a controller-owned verification receipt tied to the commit. Runway already pins the reviews to a SHA. The receipt would make the evidence behind the check and the Acceptance lines easier to inspect and enforce.

### 1. Bind deterministic checks to a commit receipt

ECC binds the validator, artifact, task, owner, and session in a local receipt and rechecks the artifact at completion. Runway's loop executes a configured `check_cmd` after committing and before pushing. It uses the result to proceed or stop, and retains an excerpt on failure. If no command is configured, the loop treats the local check as a pass and still requires GitHub checks for auto-merge. The function-review prompt asks for separate per-line evidence. The controller handles reported failures, while coverage of every Acceptance line is currently a prompt requirement. [ECC verifier][ecc-verifier] · [Runway loop][runway-loop] · [Review prompt and parsing][runway-worker] · [Local check execution][runway-runner]

Start by recording the controller's existing check in the run directory with the commit SHA, command and configuration source, exit code, and an output digest with a bounded excerpt. Record a skipped check explicitly when the repo has none configured. Require a matching receipt at the gate for repos that opt into this policy. The execution and gate already live in `runway/runner.py`, `runway/loop.py`, and `runway/gate.py`.

Then map machine-verifiable Acceptance lines to named checks defined in trusted repo configuration and account for every required line. Keep reviewer or human evidence for behavior that needs judgment or a device. ECC's useful design choice is that the task points at a registered validator whose definition lives outside the artifact being verified. [ECC verification contract][ecc-verification] · [Runway merge gate][runway-gate]

### 2. Use the retro PR to approve durable changes

ECC's memory vault separates recalled context from governed instructions. Its reference architecture proposes testing a change against a scenario before promoting it. Runway already has an approval point for durable changes in the retro PR. [ECC memory design][ecc-memory] · [ECC 2.0 reference architecture][ecc-architecture] · [Runway retros][runway-retro]

For a repeated stop, turn a representative failure into a reproducible fixture or checklist before changing a prompt or policy. Include the observed failure and the result with the proposed change in the retro PR. Use that evidence to decide which behavior becomes a committed instruction.

### 3. Put controls at the stage they govern

ECC's Claude Code hooks can block critical problems or warn near the tool call. Runway's loop runs the configured check after the commit and before pushing, then evaluates the merge policy once both reviews are in. Put deterministic project checks in `check_cmd` for consistent use across engines. [ECC hooks][ecc-hooks] · [Runway loop][runway-loop]

The merge gate checks sensitive paths after the candidate branch has been checked and pushed. For controls that must apply before the local runner executes a candidate check, the fork-hardening spec proposes a pre-check path hold and a restricted check environment. Those are proposals in this checkout. [Local check execution][runway-runner] · [Merge gate][runway-gate] · [Fork-hardening spec](../specs/2026-12-15-fork-hardening-design.md)

### 4. One handoff file for take-back

ECC's handoff stores source and target harnesses with links. Runway's take-back prompt already provides the ticket, question, and evidence paths to a fresh session. [ECC memory design][ecc-memory] · [Runway take-back][runway-take]

A portable handoff file can reuse that prompt's data if a person needs to transfer it across machines or tools. The useful fields are ticket ID, commit, failed stage, the question, and evidence paths. The underlying ticket and run record stay in Runway.

### 5. Context pressure belongs in the shaping session

ECC has explicit hooks around compaction and session summaries. Runway's live build and review sessions have a 60-minute limit. The shaping session is the natural place to keep track of decisions across compaction. [ECC hooks][ecc-hooks] · [Runway loop][runway-loop]

Save the decisions or draft spec before compacting and use that file to start the next shaping session. This fits the existing `map` and `spec` workflow.

### 6. Recover cleanly from a partial worker launch

ECC's worktree launcher tracks resources created during setup and rolls them back if a later launch step fails. In Runway, the controller records the worktree path and tmux name together after tmux starts. If tmux fails after the worktree is created, that attempt lacks the recorded worktree path used by cleanup. Record the worktree when it is created, then settle a startup failure once and clean up that attempt's resources. [ECC worktree implementation][ecc-worktrees] · [ECC rollback tests][ecc-worktree-tests] · [Runway loop][runway-loop]

## How to use them together

Use ECC's planning, testing, or review skills alongside Runway's shaping skills in the interactive session. Commit the spec when it is ready and use `file-tickets` to approve the batch. Let Runway own the queue, worktree, PR, and merge decision. Where a shared rule can run as a deterministic command, wire it into the repo check so it also applies to unattended work. [Runway filing skill][runway-filing] · [Runway loop][runway-loop] · [Merge gate][runway-gate]

### Example with a button label

Your app has a button labeled **Save** that saves a draft. You want the button to say **Save draft** so people know what it does.

1. **Decide with ECC.** Talk through the wording with ECC in your chat. Once you settle on **Save draft**, write down that exact wording so someone else can check it.
2. **Give the job to Runway.** Use `file-tickets` to turn the change into a small job. When you type **go**, Runway puts it on its list and gives it to a coding agent when there’s room.
3. **Check the result.** The agent changes the label and adds a test that looks for **Save draft**. Runway runs the app’s tests and has fresh reviewers check the change. If it qualifies for automatic merge, Runway adds it to the main branch.

## How the DataCraft tools fit with Agent Runway

**Keep one tool in charge of each batch.** For this fork, the Agent Runway app can own the tickets, pull requests, and review records. Add `pm-sp` when you want help opening and closing work sessions or checking whether the finished release meets the spec. Add Ringer for a specific piece of work that benefits from independent attempts or a reviewer with a different model. Ordinary tickets can go through Runway alone. [Runway fork guide][fork-guide] · [pm-sp workflow][pm-sp-workflow] · [Ringer README][ringer-readme]

This section was reviewed on 2026-12-15 against the fork at `d7b5cc0`, `tc-plugins` at `07289ac`, `dc-dev-plugins` at `02e866c`, Ringer at `9e9ad9f`, and CC-Share at `c003a84`. The ECC comparison above describes its earlier Runway snapshot. The sample workflow below uses the existing handoffs and identifies the two changes still in the fork's backlog. [Fork snapshot][fork-guide] · [tc-workflow][tc-readme] · [DataCraft marketplace][dc-marketplace] · [Ringer][ringer-readme] · [CC-Share][cc-share-readme] · [Runway backlog][fork-backlog]

### The short comparison

| Tool | What it does | Where the work and decisions live | Source |
| --- | --- | --- | --- |
| **ECC** | Gives coding sessions skills, hooks, memory, and tools for launching and verifying work | ECC session and work-item records. The project can hand an approved spec to Runway for delivery | [ECC README][ecc-readme] · [Runway filing skill][runway-filing] |
| **Agent Runway app** | Queues approved tickets, starts Claude Code or Codex, runs a local check after a completed build, and sends the commit to two reviewers | Runway stores tickets and runs locally. Git holds the specs and code. GitHub holds PRs and records merges. On this fork, the owner decides what merges | [Fork guide][fork-guide] · [Fork build loop][fork-loop] |
| **`pm-sp` in `dc-dev-plugins`** | Adds session opening and closeout, handoff notes, release acceptance checks, and an optional second opinion | Session records and specs in the repo. It passes approved work to Agent Runway in a repo enrolled in the app. It can also leave work in the current session | [pm-sp workflow][pm-sp-workflow] · [Second opinion][pm-sp-second-opinion] |
| **`pm` in `dc-dev-plugins`** | Runs the fuller DataCraft workflow with Ringer for delegated work. It also ships a separate runner called Runway that can take ready tickets from GitHub Issues or Linear | The separate runner reads one tracker per repo and collects work on an integration branch. It can use a Ringer review panel. The owner controls merging into the base branch | [DataCraft marketplace][dc-marketplace] · [Separate Runway engine][pm-runway] |
| **`tc-workflow` in `tc-plugins`** | Runs a full workflow in Claude Code, from brief and prototype through implementation, two fresh reviews, and release acceptance | Tickets are tracked in `docs/TASKS.md` or GitHub Issues. The plugin follows its own review and merge policy | [tc-workflow guide][tc-readme] |
| **Ringer** | Starts workers on explicitly assigned tasks, can choose a model per task, and runs checks against what they produce | A run manifest defines the work. Ringer stores worker logs and task outcomes. The project workflow decides what to do with the evidence | [Ringer task settings][ringer-readme] |
| **CC-Share** | Shares a Claude Code skill that explains when to use Ringer and how to write jobs and verification commands | It is a playbook loaded into a session. The separate Ringer CLI executes the jobs | [CC-Share playbook][cc-share-skill] |

### How the layers connect

`pm-sp` explicitly uses the Agent Runway plugin for shaping and filing. After the spec, the user's choice is saved as `runway: yes` or `runway: no`. If a larger spec or finished branch needs another opinion, `pm-sp` can ask Codex through Ringer alongside a fresh Claude reviewer. Runway still handles its own ticket reviews. `pm-sp` is packaged for Claude Code, and the Runway app can use either Claude Code or Codex for its workers. [pm-sp workflow][pm-sp-workflow] · [Second-opinion skill][pm-sp-second-opinion] · [DataCraft Codex builder][dc-codex-builder] · [Runway worker][fork-worker]

`tc-workflow` shares some Runway workflow code and copies selected files, including the credential guard and session tools, from a pinned `pm-sp` revision when it builds its plugin. An approved spec is the useful handoff from `tc-workflow` or ECC. File the spec with Agent Runway if the app should run it. For a Claude Code-only project using `tc-workflow` end to end, its own tracker and merge policy already cover delivery. The DataCraft marketplace documents `pm` and `pm-sp` as alternative setups with overlapping hooks and skills. [tc-workflow credits][tc-readme] · [Pinned source][tc-sources] · [Files reused in the build][tc-files] · [pm-sp installation][pm-sp-readme]

```mermaid
flowchart TB
  PMsp["pm-sp session and release skills"] -->|Uses Runway shaping and filing| Filing["Approved spec and Runway filing"]
  Other["ECC or tc-workflow in a coding session"] -. "Manual spec handoff" .-> Filing
  Filing --> App["Agent Runway app and local ticket queue"]
  App --> Workers["Claude Code or Codex builds and reviews"]
  App --> PR["GitHub PR for the owner"]
  PMsp -. "Optional second opinion" .-> Ringer["Ringer CLI runs workers and checks"]
  CC["CC-Share instructions for Claude Code"] -. "Guide the session calling Ringer" .-> Ringer
  PM["Full pm with its separate Runway engine"] -. "Optional review panel for that engine" .-> Ringer
```

### When one tool is enough

| Situation | Workflow |
| --- | --- |
| Several well-defined changes, with tests and reviewed PRs to come back to | Agent Runway plus the repo's local check |
| A single change you can make and verify in the same conversation | A coding session, with ECC or another skill if it helps |
| A project you want to run end to end in Claude Code with tickets in Markdown or GitHub Issues | `tc-workflow` |
| A one-off comparison between models or implementations where you can specify the check up front | Ringer. CC-Share gives Claude Code instructions for preparing the run |
| A team already using the full DataCraft setup with a GitHub or Linear ticket frontier | `pm` and its separate runner, with Ringer for the parts of that workflow that call it |

### When bringing them together earns the extra work

Consider a Mac app release that changes how updates are installed and how saved settings carry forward. You want several changes built while you're away, reviewed PRs you can merge individually, and a clear answer about whether the **combined release** works on a clean install and on an upgrade. A ticket can pass in isolation while the finished installer still breaks one of those paths.

1. **Shape the release in a normal session.** Write down what a clean install and an upgrade should do. Use the Runway shaping skills with `pm-sp` for session notes if those help. If the upgrade design is still contentious, ask for the optional second opinion before freezing the spec. This is a bounded question for Ringer, such as whether the spec covers an upgrade from the last supported version. [pm-sp workflow][pm-sp-workflow] · [Second-opinion skill][pm-sp-second-opinion]
2. **Give the approved implementation tickets to Agent Runway.** Keep the Mac running and have the repo's local check exercise the build and the tests. Runway produces the individual PRs and records their reviews. The owner decides what merges. [Fork usage guide][fork-guide] · [Fork build loop][fork-loop]
3. **Check the combined release candidate.** After the approved work is assembled, use the spec again on a named candidate commit and record the installer result. The `pm-sp` `ship-acceptance` workflow can record candidate and post-deployment checks. Ringer can add independent evidence for well-defined checks, such as comparing the clean-install and upgrade fixtures. Verify an actual device flow by hand if the acceptance check requires a real device. Leave the release decision with the owner. [Release acceptance skill][pm-sp-shipping] · [Ringer task settings][ringer-readme]

The benefit is **reviewed changes you can merge one by one, plus evidence that they work together in the release you intend to ship**. Use Runway's two reviews for individual PRs. Use Ringer when the question spans several tickets or calls for a separate test of the combined candidate. `pm-sp` carries the acceptance checks from the spec to that candidate. `tc-workflow` can cover a similar workflow within Claude Code. Adding it as a second ticket system would make one release harder to track. [Fork build loop][fork-loop] · [Ringer task settings][ringer-readme] · [Release acceptance skill][pm-sp-shipping] · [tc-workflow guide][tc-readme]

### What to carry into the fork

1. **Have Runway finish the local check even when the coding session cannot start the build tool.** While testing a change to the app's update and release settings, the restricted coding session blocked Swift's tests and the ticket stopped before Runway tried its own check. The fork already runs its local command after a successful worker outcome. The backlog proposes getting a controller-run result for the exact commit, sharing it with both reviewers, and treating an unavailable build environment as a runner problem. Ringer's task checks and ECC's verification records are examples of how to capture evidence. The separate `pm` runner also has a post-agent check, and its build path returns early on an agent failure, so the same distinction matters there. [Fork build loop][fork-loop] · [Runway backlog][fork-backlog] · [Ringer task settings][ringer-readme] · [ECC verification][ecc-verification] · [Separate runner build path][pm-runway-attempt]
2. **Give each project its Claude Code and Codex model defaults.** The app currently calls both tools without a model flag. The separate `pm` runner's template shows a model named in a project-level command, and Ringer can choose a model for each task. The fork can adopt the underlying idea with two optional project settings and a model field in the run record. That lets the owner distinguish the requested model from the model reported by the tool. [Runway worker][fork-worker] · [Separate runner setup template][pm-runway-config] · [Ringer task settings][ringer-readme] · [Runway backlog][fork-backlog]

Start with the Runway app and one representative ticket that reaches a reviewed PR. For a larger release, pass the approved spec and the candidate commit between tools and bring back the command, outcome, and evidence. Keep the tracker and the merge decision in one place. A direct Ringer integration becomes worth considering if the project repeatedly needs the same independent check and a manual handoff is taking appreciable time. [Fork usage guide][fork-guide] · [Ringer task settings][ringer-readme]

[ecc-snapshot]: https://github.com/nakulz/ECC-na/tree/bf100d562a6643406a67a0ec3c63a6b68058112f
[ecc-readme]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/README.md
[ecc-agents]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/AGENTS.md
[ecc-matrix]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/docs/architecture/harness-adapter-compliance.md
[ecc-agent-manifest]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/agent.yaml
[ecc-hooks]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/hooks/README.md
[ecc-session-start]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/scripts/hooks/session-start.js
[ecc-learning]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/skills/continuous-learning-v2/SKILL.md
[ecc-instinct-cli]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/skills/continuous-learning-v2/scripts/instinct-cli.py
[ecc-memory]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/docs/design/ecc-memory-vault.md
[ecc-launcher]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/scripts/orchestrate-worktrees.js
[ecc-worktrees]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/scripts/lib/tmux-worktree-orchestrator.js
[ecc-worktree-tests]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/tests/lib/tmux-worktree-orchestrator.test.js
[ecc-lifecycle]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/scripts/worktree-lifecycle.js
[ecc-adapters]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/docs/architecture/session-adapter-contract.md
[ecc-progress]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/docs/architecture/progress-sync-contract.md
[ecc-pane]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/scripts/lib/control-pane/server.js
[ecc-work-items]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/scripts/work-items.js
[ecc-verification]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/docs/architecture/verified-work-item-outcomes.md
[ecc-verifier]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/scripts/lib/work-item-verification.js
[ecc-architecture]: https://github.com/nakulz/ECC-na/blob/bf100d562a6643406a67a0ec3c63a6b68058112f/docs/ECC-2.0-REFERENCE-ARCHITECTURE.md
[runway-snapshot]: https://github.com/nakulz/agent-runway-na/tree/ec0559885f460b5587b8dca7773f1893bb7a412b
[runway-filing]: ../../plugin/agent-runway/skills/file-tickets/SKILL.md
[runway-app]: ../../app/Sources/Runway/RunwayCLI.swift
[runway-tickets]: ../../runway/tickets.py
[runway-loop]: ../../runway/loop.py
[runway-worker]: ../../runway/worker.py
[runway-gate]: ../../runway/gate.py
[runway-runner]: ../../runway/runner.py
[runway-github]: ../../runway/github.py
[runway-take]: ../../runway/take.py
[runway-actions]: ../../runway/actions.py
[runway-retro]: ../../runway/retro.py
[runway-readme]: ../../README.md
[fork-guide]: https://github.com/nakulz/agent-runway-na/blob/d7b5cc09ccd96d397953678db8c33e73873a3d83/README.md#running-a-batch-unattended
[fork-loop]: https://github.com/nakulz/agent-runway-na/blob/d7b5cc09ccd96d397953678db8c33e73873a3d83/runway/loop.py
[fork-worker]: https://github.com/nakulz/agent-runway-na/blob/d7b5cc09ccd96d397953678db8c33e73873a3d83/runway/worker.py#L199-L218
[fork-backlog]: ../backlog.md
[dc-marketplace]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/README.md#plugins
[dc-codex-builder]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/scripts/build_codex.py
[pm-sp-readme]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/pm-sp/README.md
[pm-sp-workflow]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/pm-sp/WORKFLOW.md
[pm-sp-second-opinion]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/pm-sp/skills/second-opinion/SKILL.md
[pm-sp-shipping]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/pm-sp/skills/ship-acceptance/SKILL.md
[pm-runway]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/pm/runway/README.md
[pm-runway-attempt]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/pm/runway/runway.py#L1331-L1384
[pm-runway-config]: https://github.com/datacraftdevelopment/dc-dev-plugins/blob/02e866cc5f10ba8e408026639af5e8aa21fa57e2/pm/runway/runway.json.github.template
[tc-readme]: https://github.com/datacraftdevelopment/tc-plugins/blob/07289ac4a09a7e91b8f0bf4c43fa7773a7408ea5/README.md
[tc-sources]: https://github.com/datacraftdevelopment/tc-plugins/blob/07289ac4a09a7e91b8f0bf4c43fa7773a7408ea5/build/sources.json
[tc-files]: https://github.com/datacraftdevelopment/tc-plugins/blob/07289ac4a09a7e91b8f0bf4c43fa7773a7408ea5/build/files.json
[ringer-readme]: https://github.com/datacraftdevelopment/ringer/blob/9e9ad9f4ac00a48c28b4b349cef983cb84fa842e/README.md#manifest-fields
[cc-share-readme]: https://github.com/datacraftdevelopment/CC-Share/blob/c003a84a5b50edd92c4da44de0703c3ab1ace3f6/README.md
[cc-share-skill]: https://github.com/datacraftdevelopment/CC-Share/blob/c003a84a5b50edd92c4da44de0703c3ab1ace3f6/skills/ringer/SKILL.md
