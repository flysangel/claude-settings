---
name: sdd-rebuild
description: Rebuild a project as a new project from an old project's constitution and specs. Run it in the new project, which needs Spec Kit; the old project is only read, never written. The maintainer decides item by item what to keep, modify, merge or drop (a spec that does not exist is derived from the old project's content, with evidence), confirms a summary, and only then does Spec Kit generate the constitution and the specs in dependency order.
argument-hint: "<old project path>"
disable-model-invocation: true
---

# sdd-rebuild

The maintainer is rebuilding an old project as a new one. The old project's own constitution
(`.specify/memory/constitution.md`) and specs (`specs/<name>/spec.md`) are the material: they are read as they are,
not summarised into another file. Where the old project has none, or only some, the missing ones are derived from
its documents, settings, tests and code, every statement with evidence.

There are two projects. The **new project** is the current folder: everything is written here. The **old project**
is the path the maintainer gives; it is read and never changed.

You do the conversation and the judgement. A script (`scripts/sdd_rebuild.py`, run only as
`uv run <this skill's folder>/scripts/sdd_rebuild.py <command>` from the new project's root) does everything that can
be decided mechanically and prints one JSON object. Its commands: `check`, `files`, `show`, `save`, `preview`,
`claim`, `verify`, `focus`, `clear`. Progress lives in `.specify/sdd-rebuild/progress.json`, which only `save` writes.

## Rules for the whole run

1. Never create, modify or delete a file in the old project, and never run a command there (no git, build or test).
2. Read only files that `files` lists, one path at a time. Documents and files marked `masked` are read only with
   `show`. Never Grep or Glob inside the old project's folders.
3. Never read or delete `.sdd-export/` or `.sdd-rebuild/lineage.json` of the old project; they are no longer used.
4. Before the maintainer confirms the summary, do not call any `speckit-*` skill and do not run `claim` or `focus`.
5. The constitution and the specs are produced only by Spec Kit (`speckit-constitution`, `speckit-specify`). The one
   manual edit allowed is removing a statement that has no basis, and only in documents generated in this run.
6. Ask with AskUserQuestion, one decision per question, the recommended option first with the reason. Use plain text
   only when that tool is not available.
7. A secret value never appears in the conversation, the progress or a document; mention only the file and the line.
8. Save after every decision with `save`. Never edit the progress file or `.specify/feature.json` by hand.
9. Do not take in brand-new requirements: say that `/sdd-grill` handles them once the rebuild is finished.
10. Do not commit or push the generated documents unless the maintainer, or the maintainer's global instructions, ask.
11. For a `reason` this skill does not list, or a script that cannot run, report the error and what was written so
    far, then stop.

At every stage state the result and the next step. If the maintainer stops midway, make sure the progress is saved
and say that no document was generated; running `/sdd-rebuild` again continues from `next`.

## Using the script

Arguments: `check [--old <path>]`; `files [--old <path>] [--scope <path>]...`; `show <path> [--old <path>]
[--lines <from>-<to>]`; `save [--refresh-source]`; `preview`; `claim <feature id> [--dir <specs/name>]`; `verify`;
`focus`; `clear`. Without `--old` the script uses the old project in the saved progress.

`save` reads the **whole** progress as one JSON object on stdin and replaces what was saved, so always send every
field, not only the change. The script fills `source`, `baseline`, `saved_at` and `fingerprint`; do not send them.
Unknown fields are refused. Send exactly these fields (a `null` where the value is not known yet):

- `schema` (2), `tool` (`"sdd-rebuild"`), `old_project` (`old.path` from `check`), `language` (text, or `null` until
  decided), `phase` (`deciding`, then `confirmed`), `stage` (`reading`, `items`, `summary`).
- `scope`: `{derive, paths}`; `derive` false means only the canonical documents are used; `paths` are relative.
- `items`: each has `id` (lowercase letters, digits and single hyphens, unique), `kind` (`principle`, `governance`,
  `feature`), `title`, `origin` (`document`, `code`, `mixed`), `document` (canonical document path; `null` only when
  `origin` is `code`), `derived`, `decision` (`null`, `keep`, `modify`, `merge`, `drop`) and `reason` (text or `null`).
  `derived` is empty when `origin` is `document`, otherwise it holds requirements `{text, evidence, status}` where
  `evidence` lists readable paths of the old project and `status` is `evidenced`, `pending`, `confirmed` or `dropped`.
- `doubts`: each has `id`, `kind` (`bug`, `contradiction`, `improvement`, `unconfirmed`), `text`, `evidence` (at least
  one path), `item` (an item `id` or `null`), `decision` (`null`, `include`, `modify`, `discard`), `result` (the text
  taken in, else `null`) and `target` (the target entry it joins, else `null`).
- `constitution`: `{action}` with `create`, `amend`, `keep` or `none`.
- `target`: `principles`, `governance` and `features`, each a list of `{id, title, from, changes}`; `changes` is the list of decided modifications as text. `from` lists the
  `id`s of items of the same kind and is never empty, except for a governance rule the maintainer agreed to keep
  after `confirmed` (Stage 7). A feature also has `depends_on` (earlier feature ids), `existing_spec` (a `specs/<name>`
  of the new project or `null`), `spec_dir` (only `claim` changes it; send the saved value) and `reviewed`.
- `generation`: `{constitution}` with `pending`, `written`, `reviewed` or `not-needed`; it is `not-needed` when the
  constitution action is `keep` or `none`.

Handle these `reason`s instead of stopping; any other one falls under rule 11.

- `save` `invalid`: read `path` (or `errors`), fix that field and save again; ask the maintainer only when the fix is
  a decision. `secret`: remove the value from what you send, naming only the file and line. `frozen`: the decisions
  were confirmed; do not retry, tell the maintainer the field cannot change. `source`: the old project cannot be
  reached; ask the maintainer to restore it, then retry. `conflict` and `os-error`: report and stop.
- `preview` `invalid`: fix each entry of `errors` by its `check`, save, preview again.
- `files` or `show` `not-readable` or `usage`: say which path and the category, then pick another file or leave it
  out. `too-large` means the scope in use is too big: have the maintainer narrow it, try it with `files --scope`, then
  `save` it as `scope: {derive: true, paths: [...]}` and repeat the `show`; `files --scope` alone changes nothing for
  `show` or for the `evidence` check of `save`, which use only the saved `scope`.
- `claim` `not-next`: run `check` and follow `next`. `none`: no new folder was made, so run `speckit-specify` again.
  `ambiguous`: ask which candidate is the one just created, then `claim --dir`. `mismatch` and `secret`: report and stop.
- `verify` or `focus` `mismatch-documents`: report the `failures` and stop.

`save --refresh-source` is for one case: `check` reports `source_changed` while the phase is still `deciding`. After the
maintainer agrees, run it to take a new snapshot, reread the documents that changed, and set the `decision` of every
affected item back to `null` so the maintainer decides it again. It cannot be used after confirmation: continue with
the original snapshot, or, when no document has been generated yet and the maintainer agrees, go back to `deciding`.
A `frozen` progress is handled the same way.

## Stage 1 — Start

Run `check` (with `--old <path>` when the path is known). When no path is given, ask the maintainer for one; do not
search for it. When more than one path is given, say only one is accepted and ask which. If `old.leftovers` is not
empty, remind the maintainer that `.sdd-export/` and `.sdd-rebuild/lineage.json` are no longer used; leave them alone.

Handle each `reason`: `speckit-missing` / `speckit-incomplete` (ask for `/sdd-init`, stop), `old-required` (ask for the
path), `old-missing` / `old-not-folder` / `old-empty` (say so, stop), `same-project` / `old-inside-new` /
`new-inside-old` (say the two folders overlap, stop), `progress-unreadable` / `progress-outdated` (ask whether to
`clear` the progress and start over), `old-mismatch` (the progress belongs to another old project; ask), `dependency`
(sdd-grill must be deployed next to this skill, stop). With saved progress, continue at `next.step`. Report `changed`
(the new project changed meanwhile) and `source_changed` (old documents changed) and ask how to proceed.

## Stage 2 — Decide the sources

Present `old.documents` (the documents that count as the old project's own) and `old.irregular` (files at those places
that are templates, blank or unreadable, with the reason). Ask the maintainer to confirm which are the documents and
whether to derive more from other content. Deriving needs a manageable read scope: when `old.inventory.too_large` is
true, ask for narrower paths and try them with `files --scope` until `too_large` is false; using only the documents
needs none. The chosen paths take effect only once they are saved as `scope: {derive: true, paths: [...]}` (Stage 3).

## Stage 3 — Read

First `save` the progress (phase `deciding`, stage `reading`) so the script takes the snapshot of the documents.
When deriving, include the scope the maintainer chose as `scope: {derive: true, paths: [...]}` in that save: `show` and
the `evidence` check use only the saved `scope`. Save again whenever the scope changes, before reading further.

Read each document with `show`. Every item a document marks as unconfirmed (`NEEDS CLARIFICATION`, or the same in its
own language) becomes its own `unconfirmed` doubt, with the document as `evidence`; the maintainer decides each one in
Stage 5 even when everything is kept, and none is taken as fact.

To derive, read documents, settings, tests and code structure, one file at a time from `files`, and propose candidate
items. Write requirements only as current behaviour, each with evidence (file paths). A feature that has a canonical
spec is taken from that spec; derive only the features that have none. When a spec and the code contradict, list a
`contradiction` doubt with both sides for the maintainer to decide, and mark where each item comes from with `origin`.
Anything doubtful is a `pending` requirement or a separate doubt (`bug`, `contradiction`, `improvement`,
`unconfirmed`). When there is nothing to propose, say so and stop.

## Stage 4 — What the new project already has

When the new project already has a constitution or specs (`check`: `constitution`, `specs`), present the differences
one item at a time: the maintainer decides whether an old feature matches an existing spec (`existing_spec`), is
generated separately, or is dropped. Existing specs are never changed.

When the new project already has a constitution, also present how its principles and governance rules differ from the
old ones, one item at a time. The maintainer decides `keep` (the existing constitution stays as it is) or `amend`.
On `amend`, only the additions and changes go to `speckit-constitution` (in Stage 7, after confirmation), which must everything else to stay as it is.

## Stage 5 — Decide item by item

Ask first whether to keep everything as it is or go through the items. Doubts and `pending` items are always asked
one by one, whichever is chosen. For each item record `keep`, `modify`, `merge` or `drop`, and in `target` which
new principle, governance rule or feature comes from which old items (`from`), with the `changes` decided. For a
contradiction, quote both sides and ask which holds. Order the features so dependencies come first. A request that
is not in the old project is not added; point to `/sdd-grill`.

## Stage 6 — Summary and confirmation

Decide `language` before asking for confirmation, because the constitution and the specs are both generated in it.

Run `preview`, fix what it reports, then present kept, modified, merged and dropped items, the conclusion of each
doubt, the source of each item (document or code), the constitution action and the order of the specs. After the
maintainer confirms, `save` with phase `confirmed`; the script then freezes the decisions.

## Stage 7 — Constitution

Give `speckit-constitution` only the confirmed principles and governance rules. The content of each `target` entry is
all of: the passage of each `from` item in the old constitution (from `show`; a derived item has none), the `derived`
requirements of those items whose `status` is not `dropped`, the entry's `changes`, and the `result` of every doubt
whose `target` is this entry. Where a change or a `result` differs from the old text, it replaces that text. Afterwards
compare both ways: every confirmed rule is present, and any extra rule is removed or first asked about; a rule kept
with the maintainer's consent is added to `target.governance` with `from: []`. A rule that was already in the new
project's constitution is not an extra rule and MUST NOT be removed; only a rule this run added without a basis is
removed or asked about. When an existing rule was changed or lost, report it. The constitution is generated in the
decided language (Traditional Chinese by default, normative words in English; follow the language of the new
project's existing documents when it differs), so decide `language` before the confirmation in Stage 6. Record `generation.constitution` as
`written`, then `reviewed`; when the action is `keep` or `none` it is `not-needed`.

## Stage 8 — Specs

In order, one spec at a time, skipping features with an `existing_spec`. First gather the whole confirmed content of
the feature, which is all of:

- the text of the document of each `from` item, printed with `show` (a derived feature has no document to show);
- the `derived` requirements of those items whose `status` is not `dropped`, without their `evidence`;
- the feature's `changes`;
- the `result` of every doubt whose `target` is this feature.

Where a change or a `result` differs from the old text, it replaces that text. Then call `speckit-specify` with all of
that content (no number is specified; references to an old spec number are replaced by the new spec or the feature
name; technical details of the old spec are not added), run `claim <feature id>`, compare both ways with the confirmed
content, then save `reviewed`. Generated specs are written in the decided language (Traditional Chinese by default,
normative words in English; follow the language of existing documents in the new project). No file path or code of the
old project goes into a spec. When generation fails, list what was and was not generated, do not write anything by
hand, and say that running `/sdd-rebuild` again continues.

## Stage 9 — Finish

Run `focus`; on `mismatch-documents` report the failures and stop. Otherwise list the location and order of every
spec, any new requirements left for `/sdd-grill`, and, when there is no constitution, the suggestion to create one with
`/sdd-grill`. Then run `clear`. Tell the maintainer the next step is `/sdd-drive`, and stop; do not start
implementing.
