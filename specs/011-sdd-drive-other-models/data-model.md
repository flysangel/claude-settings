# Data Model: sdd-drive 使用其他模型

只列出與 [008](../008-sdd-drive/data-model.md)、[009](../009-sdd-drive-parallel-tasks/data-model.md) 不同的部分。理由見 [research.md](./research.md)。

## 設定檔

`~/.claude/sdd-models.json`，格式見 [010 的 data-model](../010-sdd-models/data-model.md)。只讀取，透過 `load_config` 與 `find_exclusion`。

## 本 skill 的檔案

`.specify/sdd-drive/` 新增資料夾 `worker/`，加入自己的清單（必須是真的資料夾，不是連結）。只在其他模型執行期間存在，由 driver 在嘗試結束時刪除；
殘留時在下一次啟動前刪除，`clear` 也會刪除。

| 檔案 | 寫入者 | 內容 |
|---|---|---|
| `worker/<名稱>/brief.md` | driver | 工作說明；`<名稱>` 是任務編號或 `files` |
| `worker/<名稱>/started` | 外部工具 | 第一步建立，內容不限 |
| `worker/<名稱>/report.json` | 外部工具 | 最後一步寫入；可以有 UTF-8 BOM；超過 64 KB 或格式不符視為沒有回報 |

任務的回報，鍵完全相符：

```json
{"result": "done", "summary": "...", "reason": null}
```

`result` 是 `done`、`failed`、`needs-files`；`summary` 最多 1000 字元；`reason` 在 `result` 不是 `done` 時為非空字串，最多 1000 字元，否則為 `null`。

「列檔案」的回報：`{"tasks": [{"id": "T004", "files": ["src/a.py"]}]}`。逐一檢查，不合格的任務視為檔案不明。

## `state.json`（`schema: 2`）

| 欄位 | 規則 |
|---|---|
| `attempts[].tool` | `claude`、`agy`、`copilot`；不是 `claude` 時 `phase` 必為 `implement` |
| `attempts[].handover` | 布林：driver 因前一個模型不能用而開始的嘗試 |
| `attempts[].model` | `claude` 時同 008；其他工具時符合 010 的模型名稱格式，並做機密掃描 |
| `attempts[].session_id` | `claude` 時為 UUID；其他工具時為 `null` |
| `attempts[].model_used` | 其他工具時為 `[]`，因為無法查證 |
| `attempts[].report` | 其他工具時由 driver 依判定產生（008 的結構），其他情況為 `null`；`failed` 時 `tasks` 是做失敗的編號，`failure.reason` 取自外部工具的 `reason` |
| `attempts[].outcome` | 新增 `unavailable`，只用於其他工具 |
| `attempts[].detail.code` | 新增 `tool-missing`、`list-failed`、`unknown-model`、`no-start`、`exit-code`、`limit-text`、`no-work`、`not-allowed`、`models-invalid`、`needs-files`、`no-change`、`worker-timeout`、`history-rewritten`、`tasks-changed`、`unexpected-files`、`commit-failed` |
| `attempts[].detail.text` | 其他工具時可為輸出末段（已取代機密，最多 500 字元） |
| `launch.fallback_model` | `null`，或 `--external` 時接手的 Claude 模型 |

`tool`、`handover` 接在嘗試既有的鍵之後，`fallback_model` 接在 `at` 之後。其他欄位不變。
**讀取 schema 1**：先以 008 的規則驗證，再補上 `tool: "claude"`、`handover: false`、`fallback_model: null`。唯讀指令不寫回；下一次寫入時存成 schema 2。

## `batches.json`（`schema: 2`）

| 欄位 | 規則 |
|---|---|
| `batches[].tasks[].code` | `null`，或 research D7 的代碼 |
| `batches[].tasks[].model` | 其他工具時一律為 `inherit`，代表該嘗試的模型 |
| `batches[].tasks[].files` | 只有一個任務的批次可以是空的（檔案不明，或依序的任務） |
| `batches[].warnings` | 值不變；工具自己 commit 是 `head-moved`，只改勾選是 `tasks-changed` |

`result` 沿用 009：不能用與 `needs-files` 都是 `interrupted`。整批的違規記在嘗試的 `detail`，不改變任務各自的結果；單獨執行的任務有違規時為 `failed`。
讀取 schema 1 時補上 `code: null`。其他工具的嘗試也有 `run`；所有任務都在批次內，所以 `unbatched` 是 `[]`。

## 一筆其他模型的嘗試

```text
開始 → 檢查設定檔、排除、工具、模型清單
  └─ 迴圈：
       ├─ 沒有未勾選的任務 ───────────────→ 008 的 verify_phase → succeeded 或 verify-failed
       ├─ 挑選候選（兩個以上且還沒有檔案清單 → 先列檔案）
       ├─ 重新檢查設定檔與排除 → 查用量 → 決定這一批 → 同時啟動 → 等全部結束
       ├─ 判定每個任務 → 檢查整批 → 勾選 → commit
       ├─ 有做失敗或違規 ────────────────→ failed（child-failed）或 verify-failed（其他代碼）
       ├─ 有不能用 ──────────────────────→ unavailable
       └─ 其餘（完成、needs-files）→ 下一圈
```

做失敗與不能用同時出現時，以做失敗為準。一批有多個原因時，`detail.code` 以整批的違規優先，其次是任務順序的第一個。

| `outcome` | 算失敗 | 下一步 |
|---|---|---|
| `unavailable` | 否 | 同一個 driver 內換手；`models-invalid` 時停止 |
| 其他工具的 `interrupted`（driver 消失） | 否 | `run`，不是 `resume` |
| `failed`、`verify-failed` | 是 | 停止；下一次由 Claude 執行 |
| `succeeded` | 否 | 測試 |

## 換手

```text
run --external → 第 1 個模型 ─ unavailable → 第 2 個模型 ─ … ─ unavailable → Claude（fallback_model）→ 依 008、009
```

- `launch.fallback_model` 由 driver 在清除 `launch` 之前讀入記憶體。
- 找不到的工具、已不允許時也記一筆 `unavailable`，讓回報列出每個換手的原因。專案已不允許使用其他模型時直接由 Claude 接手。
- 換手嘗試的 `reason` 由腳本以英文產生，寫出前一個模型與它的 `detail.code`；第一筆使用主 session 的 `--reason`。
- `watch` 沒有起始編號時，往回包含 `auto` 或 `handover` 為 `true` 的嘗試，直到第一筆兩者皆否。
- driver 在兩筆嘗試之間消失，使最後一筆停在 `unavailable` 時，下一次從 `run` 開始，仍可用其他模型。

## spec 的狀態

在 008 的規則之前先檢查**修復**（plan 與 tasks 必須已產生）。取該 spec 最後一筆 `succeeded`、`failed` 或 `verify-failed` 的 implement 嘗試，
同時符合下列條件時，`next_phase` 為 `implement`、`state` 為 `failed`，即使任務已全部勾選：

1. `tool` 不是 `claude`；
2. 它是 `failed` 或 `verify-failed`，或 `at` 不早於它 `ended_at` 的最後一筆測試 `exit_code` 不是 0。

## `status` 的新欄位

| `external` 的欄位 | 內容 |
|---|---|
| `config` | `absent`、`valid`、`invalid`、`conflict`、`unreadable`；缺少 sdd-models 時為 `null` |
| `models` | `[{"tool", "model", "found"}]`，依優先順序；不是 `valid` 時為空 |
| `excluded` | `true`、`false`，或 `null`（無法判斷） |
| `excluded_by` | 造成排除的路徑，或 `null` |

`next.external` 只在 `action: run` 且 `phase: implement` 時有值：`{"allowed": true, "reason": null}`。不允許時 `reason` 由上而下取第一個成立的：
`no-settings`、`no-models`、`excluded`、`project-unknown`、`failed-before`。`next.repair` 為布林，表示上節的修復；沒有下一個 spec 時為 `null`。
`leftovers` 另外在「最後一筆是其他工具的 `interrupted`，且指紋相同」時為 `true`。
