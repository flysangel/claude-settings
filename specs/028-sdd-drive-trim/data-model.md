# Data Model: sdd-drive 精簡並記錄自行決定的事項

取代 [019 的 data-model](../019-sdd-drive-slim/data-model.md) 中與下文不同的部分。位置都是專案的 `.specify/sdd-drive/`，不入庫；只有第 3 節的檔案入庫。

## 1. 步驟紀錄：`state.json`（schema 3）

| 欄位 | 內容 |
|---|---|
| `tool` | `"sdd-drive"` |
| `schema` | `3` |
| `attempts` | 每次登記的步驟，`id` 遞增，只有最後一筆可以沒有結果 |
| `tests` | 每次測試：`spec`、`tasks_hash`、`command`、`exit_code`、`head`、`at`（不變） |

`attempts` 每一筆的欄位依序為：`id`、`spec`、`phase`、`agent`、`started_at`、`ended_at`、`outcome`、`report`、`problems`、`worktree`、`task_ids`、`convergence`、`tasks_hash`、`appended`。
除了刪除 `model` 與 `reason`，意義與驗證規則不變。最上層刪除 `baseline` 與 `baseline_reset`。

### 讀取舊紀錄

| 讀到的內容 | 結果 |
|---|---|
| schema 3 | 驗證後使用 |
| schema 2 | 去掉 `baseline`、`baseline_reset` 與每筆的 `model`、`reason`，再依 schema 3 驗證。`status` 不寫入；下一次寫入存成 schema 3 |
| schema 1、其他值、無法解析或驗證不過 | `state-unreadable`，不改動檔案 |

沒有結果的最後一筆在轉換後仍是未結束的步驟。

## 2. 其他檔案

| 檔案 | 變更 |
|---|---|
| `open-step.json` | 升為 schema 2，刪除 `plan_items`；其他欄位不變。舊格式視為無法讀取（`snapshot-unreadable`） |
| `test-run.json`、`brief.md`、`lock`、`.gitignore` | 不變 |
| `plan-inputs.json` | 不再使用。仍認得它是自己的檔案，第一次寫入 `state.json` 後刪除 |
| `cancel`、`batches.json`、`plan-handover.json` | schema 1 的檔案，不再認得；存在時是 `conflict` |

受保護的檔案不變：constitution、所有 `spec.md` 與 `plan-input.md`、所有 checklist、Spec Kit 的檔案與兩家的 `speckit-*` skill。`decisions.md` 不在其中。

## 3. 自行決定的事項：`specs/<name>/decisions.md`

每份 spec 最多一份，由 implement 的執行者撰寫並提交。格式見 [contracts/decisions.md](./contracts/decisions.md)。

| 內容 | 規則 |
|---|---|
| 編號 | `D001` 起遞增；接續時不重編 |
| 類別 | `A` 到 `G` 之一；不確定時取較前面的 |
| 決定與檔案 | 必填；影響多個檔案時記一項並全部列出 |
| 文件的空白 | 必填：哪份文件沒有規定什麼 |
| 比較過的做法 | 必填；沒有比較過時照實寫明 |
| 理由 | 必填 |

沒有任何項目時，檔案只寫明沒有。程式不解析也不驗證這個檔案。

## 4. 一份 spec 的狀態

依序判斷，第一個成立的就是下一步：

| 條件 | 下一步 |
|---|---|
| 最近一次步驟沒有通過或被放棄，且它的前提仍在（規則不變） | 重做該步驟 |
| `plan.md` 沒有產生 | plan |
| `tasks.md` 沒有產生 | tasks |
| 有未勾選的任務 | implement |
| 沒有以目前的 `tasks.md`（git 專案還要目前的 HEAD）通過的測試 | 測試 |
| 沒有以目前的 `tasks.md` 做過 `converged` 的對照檢查 | check |
| 以上都不成立 | 無，`done` |

已是 `done`（任務全部勾選，且有對應目前 `tasks.md` 的 `converged`）時先回傳 `done`，不因後來的 commit 重測。所有 spec 都適用，沒有例外。

`next.action` 只有 `step-open`、`start`、`test`、`none`。
