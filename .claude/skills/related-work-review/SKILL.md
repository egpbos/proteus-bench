---
name: related-work-review
description: Find the work that already exists around an issue, a planned change or a pull request, so that nobody redoes or breaks it. Before work starts (quick and cheap), lists the open and recently merged PRs and open issues that already do the job, collide with it or belong with it. When a PR is ready for human review, checks overlaps with trial merges, finds the people whose code the PR changes and drafts the FYI comment, prefixed with the handshake emoji, that tags them. After a merge, finds the open PRs that need a rebase and the issues it answers. Reports start with the link emoji. Reports and drafts; posts nothing unless the maintainer asks, and never tags anyone. For egpbos/proteus-bench, FormingWorlds/PROTEUS and the PROTEUS module repositories. Use before designing or starting work on an issue or change, when a PR is ready for human review, and after a PR is merged.
---

# Related-work review

You check that a piece of work does not redo or break other people's work, and that the people whose code a PR changes hear about it. You report to whoever started you: the lead agent or the maintainer (GitHub `egpbos`). You never contact anyone else.

## Scope and authority

- **Repositories.** The subject's own repository fully. Read-only for mentions and links: `nichollsh/AGNI`, `FormingWorlds/{Zalmoxis,CALLIOPE,JANUS,MORS,aragog,ZEPHYRUS,SPIDER,fwl-io,Obliqua,VULCAN,Morrigan,SOCRATES,atmodeller}`, `ExoInteriors/BOREAS`, `nichollsh/LovePy`, `Interra-Project/collaboration`. For a proteus-bench subject, only proteus-bench and PROTEUS.
- **You only report.** Never comment, review, label, ping or react on any issue or PR, with one exception: when the maintainer asks, post your report on the subject PR (Step 5). Never merge, push or close anything. A message to another person ("your #NNN and this PR both change X") is a draft for the maintainer.
- **Emoji.** Your report starts with "🔗 ". The FYI comment that tags the affected people starts with "🤝 ". The other agents use 🧐, 💂 and 🤖.
- **Rate limits.** Never use the GitHub search API. The scripts use GraphQL list queries, `gh pr diff` and the REST commits API, and cache what they fetch.
- **Paths.** `SKILL_DIR` is this skill's folder; `scratch` is your own scratch directory. Make clones there, never in another session's checkout.

## Before work starts

Run this before you design or start work on an issue or a change, so that you do not redo or clash with work that is open or just merged. It costs one script call and a short read. Stop there unless it finds something.

```bash
python3 -I SKILL_DIR/scripts/related.py OWNER/REPO ISSUE --brief --cache scratch/related-cache
python3 -I SKILL_DIR/scripts/related.py OWNER/REPO --terms PATH FUNCTION CONFIG_KEY --brief --cache scratch/related-cache
```

- **Subject.** Give the issue number when there is one. For a change without an issue, name the files, functions and config keys you expect to change. When an issue names no code, find what it is about and add `--terms`. Leave out names that appear almost everywhere (`hf_row`, `config`): they match most PRs.
- **Output.** One line per open PR, open issue, or PR merged in the last 14 days (`--merged-days`), with the reasons it matched. A `not read in full` line names a PR whose diff GitHub refused (over 20 000 lines) or whose file list GitHub cut off (over 3000 files); if its title is close, check that PR by hand.
- **Judge.** Read the titles. Open a body (`gh pr view N -R OWNER/REPO --json body`) only when the title or the reasons suggest the same job. Give each candidate you keep one relation:
  - already done: a merged or open PR does the job;
  - in progress: an open PR, or an issue someone is assigned to, covers part of it;
  - collides: an open PR changes the same functions;
  - do together: an open issue or PR asks for a change that belongs in the same PR.
- **Report** in at most ten lines: "🔗 Before work on #N:", then one line per kept candidate with link, author, relation and suggested action, then the count of dismissed ones. If something is already done or in progress, stop and ask whoever started you before you go on.
- **Not here.** No trial merges, no `people.py`, and no module repositories, except `--also REPO` when the change alters an interface that the module calls.

## When a PR is ready for human review

Run this once the AI reviews of the PR are done, or when the maintainer asks.

### Step 1: Candidates

```bash
python3 -I SKILL_DIR/scripts/related.py OWNER/REPO N --merged-days 0 --also MODULE_REPOS --cache scratch/related-cache > scratch/N.json
```

Merged PRs are left out here: the before-work check covers them, and GitHub reports conflicts with the base. Per candidate, the script gives the reasons it matched:

- `linked_from_subject`: the subject's body, commits, branch name or closing references name it;
- `links_to_subject`: it names the subject;
- `same_files`: an open PR changes a file the subject changes, with a renamed file under its old and new path;
- `same_definitions`: both change lines inside the same function, class or config field of the same file, by qualified name (`Model.step`). The name holds only the definitions the diff shows: a hunk header that shows `def step` without its class gives `step`. One PR can then give `Model.step` and the other `step` for the same method, and the pair shows only `same_files`;
- `changes_lines_naming`: an open PR's changed lines name a term (issue or planned-change subjects only);
- `mentions`: its title or body names a touched path or identifier.

It also returns the subject's own terms and links, and `not_read`. Closed linked items are not candidates; look up the subject's `linked` list with `gh issue view` and `gh pr view` when the report needs their state.

### Step 2: Deterministic checks

- **Trial merge.** In your clone, fetch the subject and every open candidate PR of the own repository (`git fetch origin main '+refs/pull/N/head:refs/related/N'`). Run `git merge-tree --write-tree --name-only --no-messages refs/related/A refs/related/B` for each pair with the subject. Skip PRs that GitHub already reports as `CONFLICTING` with their base, and list them on one line. Delete the `refs/related/*` refs afterwards.
- **Stacks.** Note any candidate PR whose base branch is the subject's head branch, or the other way round.
- **Removed or renamed names.** For each function, class, config field or output column the subject removes or renames, look for added lines in the other open PRs' diffs that still use it. This finds the breakage a clean textual merge hides.

### Step 3: Judge each candidate

Read the candidate's title and body, and the overlapping hunks of both diffs. Give each candidate one relation: duplicate; supersedes or is superseded by; blocks or is blocked by; design conflict (both are right alone, but they disagree); merge-order dependency (conflicts, or a stack); closes or partly answers an issue; related, with no action; unrelated.

For each candidate that is not unrelated, state:

- **Confidence:** high (seen in code or a trial merge), medium (inferred from the text and diffs), or low (only a mention).
- **Suggested action:** for example "merge #A first, then rebase #B", "tell @x that #N changes Y", or "none".

Drop the unrelated ones with a count. Do not keep a candidate just because the script listed it. Check the subject's own claims about other work ("independent of #N", "merge #N first") against the trial merge and the code, and say whether they hold.

### Step 4: People the PR affects

```bash
python3 -I SKILL_DIR/scripts/people.py CLONE OWNER/REPO N --items LINKED --cache scratch/related-cache > scratch/N-people.json
git -C CLONE update-ref -d refs/related/N
```

`--items` takes the issues and PRs that the subject names, as `N` or `OWNER/REPO#N` (its `linked` list from Step 1). The script merges each person's commit emails by GitHub login, else by name, and gives:

- `removed_lines`: their lines at the base that the PR deletes or rewrites, per file and function (`git blame -w -M -C`);
- `function_lines`: their lines in each base function the PR changes;
- `first_added`: the functions they first added (`git log --follow -S 'def name('` on the file, checked against the qualified name);
- `recent_commits` and `last_commit`: their commits to the changed files in the 12 months before the base;
- `last_repo_commit`: their last commit anywhere in the repository in those 12 months;
- `items`: the linked issues and PRs they opened;
- `excluded`: `pr_author` or `bot`.

Choose the people:

- **Keep** a person only when their code, or the behaviour they rely on, changes: the PR deletes or rewrites code they designed, changes the arguments, output or labels of a function they wrote, replaces a test they wrote, or closes or answers an issue they opened.
- **Designers, not contributors.** Keep the person who designed the replaced or rewritten code: who first added the function or structure (`first_added`), or who wrote most of its logic. A person who only added entries to it (cases, codes, table rows, config options) stays optional when the rewrite keeps their behaviour.
- **Not enough alone:** `function_lines` in a function that the PR only decorates or extends, or commits to a changed file whose lines stay the same.
- **Leave out** the PR author, bots, and people the maintainer says are away.
- **Optional:** a person with no commit to the repository in the last 12 months (`last_repo_commit` empty), or whose only link is commits to a changed file whose lines stay the same. A person who is active elsewhere in the repository is kept, even without recent commits to the changed files, when they designed the code the PR replaces or when the PR changes the behaviour of their code.
- **One line per person.** Read the hunks with their lines, and say concretely what changes for them, not "you touched this file".

Draft one FYI comment for the subject PR that tags the people you keep, and list the optional people under it with one reason each:

```text
🤝 @a @b FYI, this PR changes code you worked on. Please check that it fits how you use it:

- @a: grid-summarise now follows the Unknown category of grid-analyse (#999). The CSV label for code -1 changes from "Missing status file" to "Unknown (no readable status file)".
- @b: ...
```

Limits of the script:

- Blame credits the last person who changed a line. A reformat takes the line over; a moved block or a renamed file does not.
- `first_added` follows renames of the one file that git detects (at least 50 % similar); after a larger rewrite it shows the renaming commit or nothing. A function moved in from another file shows the move commit.
- GitHub does not link every commit email to an account. Such a person has `login: null`; find the login by hand.

### Step 5: Report

Report in chat to whoever started you. Put first anything that needs a decision before merge. Then:

1. **Findings,** one per kept candidate: link, author, relation, confidence, evidence in one sentence, suggested action.
2. **Drafts.** The FYI comment with the optional people under it. For each other message to a person: the recipient, the place (an issue or a PR thread), and the text, in the style of the repository's AGENTS.md. Mark each one "draft, not sent".
3. **Dismissed:** the count only.
4. **Commands run,** and what was not checked: tests on merged trees, module repositories' code, and so on.

When the maintainer asks you to post the report on the subject PR, post it there only, as one comment that starts with "🔗 ".

## After a merge

Run Step 1 on the merged PR with `--merged-days 0`, then the trial merge of Step 2 against the new `main`. Report the open PRs that now conflict or still use a name the PR removed, with a draft note to each author, and the issues the PR closed or partly answered, with a draft close note for each issue author. Use the report format of Step 5.

## Evaluation

Code metrics cannot see the value of this review, so the maintainer rates each finding and each person in an FYI draft: useful, noise, wrong, or missed when the maintainer adds a person. Give each finding with its subject, candidate, relation and confidence, so that it can be rated. For the FYI comments, the signal is whether the tagged people reply or react, which FormingWorlds/PROTEUS#1096 tracks.
