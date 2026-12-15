# Data Model: sdd-rebuild

唯一的持久資料是新專案的進度檔 `.specify/sdd-rebuild/progress.json`（不入庫，完成後清除）。其餘實體由腳本即時計算。
欄位名稱以本文件為準；指令見 [contracts/cli.md](./contracts/cli.md)。

## OldProject（即時計算，唯讀）

| 欄位 | 說明 |
|---|---|
| `path` | 真實路徑 |
| `state` | `ok`、`missing`、`not-folder`、`empty`、`same`、`old-inside-new`、`new-inside-old` |
| `documents` | 正規文件：`[{path, kind: "constitution" \| "spec", sha256, masked}]`，constitution 在前，spec 依資料夾名稱排序 |
| `irregular` | 在慣例位置但不正規的文件：`[{path, why: "template" \| "empty" \| "encoding" \| "not-regular"}]` |
| `leftovers` | 存在的 `.sdd-export`、`.sdd-rebuild/lineage.json`；只判斷存在 |
| `inventory` | `files`、`bytes`、`too_large`、`areas`、`skipped`（各類數量）、`secret_files`、`ignore_source` |

`sha256` 以換行統一為 LF 後的內容計算。排除類別：`ignored`、`dependency`、`build`、`tooling`、`generated`、`secret`、`binary`、
`large`、`planning`。正規文件不受範圍（scope）限制，永遠可讀；`.specify/` 內只有 constitution 可讀。
符號連結除了自己的路徑，也以解析後目標的路徑套用同一組排除規則，且在開檔前判定；目標在專案外或被 git 忽略時為 `ignored`。

## Progress（schema 2）

| 欄位 | 由誰寫 | 說明 |
|---|---|---|
| `schema`、`tool` | Claude | `2`、`"sdd-rebuild"` |
| `old_project` | Claude | `check` 的 `old.path`，之後不變 |
| `language` | Claude | 文件語言，確認前可為 `null` |
| `phase` | Claude | `deciding` → `confirmed` |
| `stage` | Claude | `reading`、`items`、`summary` |
| `scope` | Claude | `{derive: bool, paths: [相對路徑]}`；`derive` 為 `false` 表示只用正規文件 |
| `items` | Claude | 舊專案的項目與決定 |
| `doubts` | Claude | 疑點與待確認項目 |
| `constitution` | Claude | `{action: "create" \| "amend" \| "keep" \| "none"}` |
| `target` | Claude | `{principles: [], governance: [], features: []}` |
| `generation` | Claude | `{constitution: "pending" \| "written" \| "reviewed" \| "not-needed"}` |
| `source` | 腳本 | `{documents: [{path, kind, sha256, text}]}`，第一次 `save` 取得的快照；`text` 已遮蔽機密行 |
| `baseline` | 腳本 | 第一次確認時新專案 constitution 與既有 spec 的雜湊 |
| `saved_at`、`fingerprint` | 腳本 | 用來告知中斷期間新專案有哪些變動 |

沒有世代、世代紀錄與教訓的欄位；任何未列出的欄位都被拒收。

### Item（舊專案的一個原則、治理規則或功能）

| 欄位 | 說明 |
|---|---|
| `id` | 小寫英數與單一連字號，在 `items` 內唯一；只在這次重建中有意義 |
| `kind` | `principle`、`governance`、`feature` |
| `title` | 舊文件中的標題，或導出時的名稱 |
| `origin` | `document`、`code`、`mixed`：內容來自正規文件、從專案內容導出、兩者都有 |
| `document` | 正規文件路徑；`origin` 為 `code` 時為 `null` |
| `derived` | 導出的需求 `[DerivedRequirement]`；`origin` 為 `document` 時為 `[]`，其餘至少一項 |
| `decision` | `null`、`keep`、`modify`、`merge`、`drop` |
| `reason` | 維護者捨棄的理由，可為 `null` |

### DerivedRequirement

| 欄位 | 說明 |
|---|---|
| `text` | 目前實際的行為，或（原則）目前遵循的規則 |
| `evidence` | 舊專案的相對檔案路徑，必須是掃描結果中可讀的檔案 |
| `status` | `evidenced`（有依據）、`pending`（待確認）、`confirmed`（維護者已決定為事實）、`dropped` |

### Doubt

| 欄位 | 說明 |
|---|---|
| `id` | 在 `doubts` 內唯一 |
| `kind` | `bug`、`contradiction`、`improvement`、`unconfirmed`（舊文件中的待確認項目） |
| `text` | 描述；`contradiction` 要寫出兩邊 |
| `evidence` | 檔案路徑，至少一項 |
| `item` | 相關項目的 `id`，或 `null` |
| `decision` | `null`、`include`、`modify`、`discard` |
| `result` | `include`、`modify` 時為納入的文字；其餘為 `null` |
| `target` | 納入到哪個 `target` 項目的 `id`；`discard` 時為 `null` |

### Target 的項目

三種都有 `id`（在 `target` 內唯一）、`title`、`from`（來源 `items` 的 `id`，至少一個，且 `kind` 相同）、`changes`（維護者決定的修改，文字清單）。
功能另有：

| 欄位 | 說明 |
|---|---|
| `depends_on` | 排在它之前的功能 `id` |
| `existing_spec` | 對應到新專案既有的 `specs/<名稱>`，不另外產生；否則 `null` |
| `spec_dir` | 產生後的 `specs/<名稱>`，只由 `claim` 寫入 |
| `reviewed` | 已與確認的內容比對 |

功能的內容 = `from` 各項的正規文件全文（快照）+ 狀態不是 `dropped` 的導出需求 + `changes` + 納入此功能的疑點 `result`。
原則與治理規則同理，正規文件只取該項目所屬的段落。

## 驗證規則

每次 `save` 都檢查：格式、`id`、沒有未知欄位、沒有程式碼區塊、沒有疑似機密、`kind` 與 `from` 一致、`depends_on` 只指向前面的功能、
`document` 在快照中、新增的 `evidence` 可讀（舊專案無法存取時回報 `source`；先前已存的依據不重查）。

`phase` 變為 `confirmed` 時另外檢查，任一不符即拒絕：

| check | 規則 | 需求 |
|---|---|---|
| `undecided` | 每個 item 與 doubt 都有決定 | FR-007、FR-011 |
| `pending` | 沒有 `pending` 的導出需求 | FR-021 |
| `evidence` | `evidenced` 的導出需求至少有一個依據 | FR-006 |
| `uncovered-document` | 快照的每份 spec 恰好屬於一個 feature item；有 constitution 時至少有一個 principle 或 governance item | SC-003 |
| `disposition` | `keep`：恰好在一個 `target` 項目，且 `from` 只有它、`changes` 為空；`modify`：在一個以上 `target` 項目，且有 `changes`、`dropped` 的需求或納入的疑點；`merge`：恰好在一個 `target` 項目，`from` 至少兩個；`drop`：不在任何 `from` | FR-011 |
| `doubt-target` | `include`、`modify` 的疑點有 `result` 且 `target` 存在 | FR-007 |
| `order` | 有 `existing_spec` 的功能排在最前；相依的功能在前 | FR-014 |
| `existing-spec` | `existing_spec` 存在於新專案，且不重複 | FR-017 |
| `constitution` | 新專案已有 constitution 時只能 `keep` 或 `amend`；`target` 沒有原則時只能 `keep` 或 `none`；其他情況為 `create` | FR-017 |
| `language` | 不為 `null` | FR-024 |
| `empty` | `target.features` 至少一項 | FR-010 |

維護者納入一個疑點到 `keep` 的項目，表示內容改變，決定應為 `modify`；腳本以 `disposition` 回報。

## 狀態轉換

```text
（無進度）→ save：deciding（reading → items → summary）→ save：confirmed
  → constitution（pending → written → reviewed，或 not-needed）
  → 每個功能依序：specify → claim → review
  → focus（驗證全部文件）→ clear →（無進度）
```

- `deciding` 期間可自由修改，也可用 `--refresh-source` 重取快照；受影響的項目要重新請維護者決定。
- `confirmed` 之後，`items`、`doubts`、`target` 的內容、`scope`、`language`、`constitution.action` 凍結；
  只有 `generation`、`reviewed` 可以往前，`spec_dir` 只由 `claim` 改變。例外：`target.governance` 可在後面新增
  經維護者同意保留的規則，其 `from` 為 `[]`（FR-015 的「先經維護者同意才保留」）。
- 尚未產生任何文件時，可以退回 `deciding`；之後不行。「已產生」包含尚未記錄在進度中的文件：constitution 與 `baseline` 不同，
  或有尚未 `claim` 的新 spec 資料夾（含 `spec.md`）。
