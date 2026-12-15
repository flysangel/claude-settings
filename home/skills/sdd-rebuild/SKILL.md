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

Present `old.documents` (the documents that count as the old project's own) and `old.irregular` (files at those
places that are templates, blank or unreadable, with the reason). Ask the maintainer to confirm which are the
documents and whether to derive more from other content. Deriving needs a manageable read scope: when
`old.inventory.too_large` is true, ask for narrower paths (`files --scope`); using only the documents needs none.

## Stage 3 — Read

First `save` the progress (phase `deciding`, stage `reading`) so the script takes the snapshot of the documents.
Read each document with `show`. To derive, read documents, settings, tests and code structure, one file at a time
from `files`, and propose candidate items. Write requirements only as current behaviour, each with evidence (file
paths); anything doubtful is a `pending` requirement or a separate doubt (`bug`, `contradiction`, `improvement`,
`unconfirmed`). When there is nothing to propose, say so and stop.

## Stage 4 — What the new project already has

When the new project already has a constitution or specs (`check`: `constitution`, `specs`), present the differences
one item at a time: the maintainer decides whether an old feature matches an existing spec (`existing_spec`), is
generated separately, or is dropped. Existing specs are never changed.

## Stage 5 — Decide item by item

Ask first whether to keep everything as it is or go through the items. Doubts and `pending` items are always asked
one by one, whichever is chosen. For each item record `keep`, `modify`, `merge` or `drop`, and in `target` which
new principle, governance rule or feature comes from which old items (`from`), with the `changes` decided. For a
contradiction, quote both sides and ask which holds. Order the features so dependencies come first. A request that
is not in the old project is not added; point to `/sdd-grill`.

## Stage 6 — Summary and confirmation

Run `preview`, fix what it reports, then present kept, modified, merged and dropped items, the conclusion of each
doubt, the source of each item (document or code), the constitution action and the order of the specs. After the
maintainer confirms, `save` with phase `confirmed`; the script then freezes the decisions.

## Stage 7 — Constitution

Give `speckit-constitution` only the confirmed principles and governance rules (the text comes from `show` of the
old constitution plus the decided changes). Afterwards compare both ways: every confirmed rule is present, and any
extra rule is removed or first asked about; a rule kept with the maintainer's consent is added to `target.governance`
with `from: []`. Record `generation.constitution` as `written`, then `reviewed`; when the action is `keep` or `none`
it is `not-needed`.

## Stage 8 — Specs

In order, one spec at a time: print the sources with `show`, call `speckit-specify` with that content (no number is
specified; references to an old spec number are replaced by the new spec or the feature name; technical details of the
old spec are not added), run `claim <feature id>`, compare both ways with the confirmed content, then save
`reviewed`. Generated specs are written in the decided language (Traditional Chinese by default, normative words in
English; follow the language of existing documents in the new project). No file path or code of the old project goes
into a spec. When generation fails, list what was and was not generated, do not write anything by hand, and say that
running `/sdd-rebuild` again continues.

## Stage 9 — Finish

Run `focus`; on `mismatch-documents` report the failures and stop. Otherwise list the location and order of every
spec, any new requirements left for `/sdd-grill`, and, when there is no constitution, the suggestion to create one with
`/sdd-grill`. Then run `clear`. Tell the maintainer the next step is `/sdd-drive`, and stop; do not start
implementing.
