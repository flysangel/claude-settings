# Data Model: sdd-drive 使用其他模型

只列出與 [008 的 data-model](../008-sdd-drive/data-model.md) 不同的部分。理由見 [research.md](./research.md)。

## 設定檔

`~/.claude/sdd-models.json`，格式見 [009 的 data-model](../009-sdd-models/data-model.md)。只讀取，透過 `load_config` 與 `find_exclusion`。

## 本 skill 的檔案

`.specify/sdd-drive/` 新增兩個檔案，都只在其他模型執行期間存在，由 driver 在嘗試結束時刪除；殘留時在下一次啟動前刪除，`clear` 也會刪除。

| 檔案 | 寫入者 | 內容 |
|---|---|---|
| `worker-brief.md` | driver | 工作說明 |
| `worker-report.json` | 其他模型 | 008 的回報結構；可以有 UTF-8 BOM；超過 64 KB 視為無效 |

## 紀錄（`state.json`，`schema: 2`）

| 欄位 | 規則 |
|---|---|
| `attempts[].tool` | `claude`、`agy`、`copilot`；不是 `claude` 時 `phase` 必為 `implement` |
| `attempts[].handover` | 布林：driver 因前一個模型不能用而開始的嘗試 |
| `attempts[].model` | `claude` 時同 008；其他工具時符合 009 的模型名稱格式，並做機密掃描 |
| `attempts[].session_id` | `claude` 時為 UUID；其他工具時為 `null` |
| `attempts[].model_used` | 其他工具時為 `[]`，因為無法查證 |
| `attempts[].outcome` | 新增 `unavailable`，只用於其他工具 |
| `attempts[].detail.code` | 新增 `tool-missing`、`exit-code`、`no-progress`、`no-work`、`limit-text`、`not-allowed`、`history-rewritten`、`worker-timeout`、`models-invalid` |
| `attempts[].detail.text` | 其他工具時可為輸出末段（已取代機密，最多 500 字元） |
| `launch.fallback_model` | `null`，或 `--external` 時接手的 Claude 模型 |

`tool`、`handover` 接在嘗試既有的鍵之後，`fallback_model` 接在 `at` 之後。其他欄位不變。

**讀取 schema 1**：先以 008 的規則驗證，再補上 `tool: "claude"`、`handover: false`、`fallback_model: null`。唯讀指令不寫回；下一次寫入時存成 schema 2。

## 嘗試的結果

| `outcome` | 算失敗 | 下一步 |
|---|---|---|
| `unavailable` | 否 | 同一個 driver 內換手；driver 已消失時，下一次從 `run` 開始 |
| 其他工具的 `interrupted` | 否 | `run`，不是 `resume` |
| `failed`、`verify-failed` | 是 | 停止；下一次由 Claude 執行 |
| `succeeded` | 否 | 測試 |

判定順序見 research D5。「專案有改變」指 HEAD 改變，或沒有被忽略的檔案內容改變。

## 換手

```text
run --external
  └─ 重新讀取設定檔
       ├─ 有還沒試過且可以使用的模型 → 嘗試 ─┬─ succeeded ────────────→ 結束
       │                                  ├─ failed、verify-failed ─→ 結束（停止流程）
       │                                  └─ unavailable ──────────→ 回到「重新讀取設定檔」
       ├─ 沒有，或已不允許 → Claude（fallback_model）→ 依 008，包括用量上限的自動接續
       └─ 設定檔無效 → 記一筆 Claude 的 launch-failed（models-invalid），不啟動 → 結束
```

- 第一筆嘗試在 `run` 建立。它在啟動前變成不允許時，記為 `unavailable`、`not-allowed`，再由 Claude 接手；設定檔變成無效時，也先這樣記錄，再依上圖結束。
- 找不到的工具同樣記一筆 `unavailable`（`tool-missing`），讓回報列出每個換手的原因。
- 換手嘗試的 `reason` 由腳本以英文產生，寫出前一個模型與它的 `detail.code`；第一筆使用主 session 的 `--reason`。
- `watch` 沒有起始編號時，往回包含 `auto` 或 `handover` 為 `true` 的嘗試，直到第一筆兩者皆否。

## spec 的狀態

在 008 的規則之前先檢查**修復**（plan 與 tasks 必須已產生）。取該 spec 最後一筆 `succeeded`、`failed` 或 `verify-failed` 的 implement 嘗試，同時符合下列條件時，
`next_phase` 為 `implement`、`state` 為 `failed`，即使任務已全部勾選：

1. `tool` 不是 `claude`；
2. 它是 `failed` 或 `verify-failed`，或 `at` 不早於它 `ended_at` 的最後一筆測試 `exit_code` 不是 0。

## 下一步與可用性

`status` 新增頂層的 `external`：

| 欄位 | 內容 |
|---|---|
| `config` | `absent`、`valid`、`invalid`、`conflict`、`unreadable`；缺少 sdd-models 時為 `null` |
| `models` | `[{"tool", "model", "found"}]`，依優先順序；不是 `valid` 時為空 |
| `excluded` | `true`、`false`，或 `null`（無法判斷） |
| `excluded_by` | 造成排除的路徑，或 `null` |

`next.external` 只在 `action: run` 且 `phase: implement` 時有值：`{"allowed": true, "reason": null}`。不允許時 `reason` 由上而下取第一個成立的：
`no-settings`、`no-models`、`excluded`、`project-unknown`、`failed-before`。`next.repair` 為布林，表示上節的修復；沒有下一個 spec 時為 `null`。

`leftovers` 在 008 的條件之外，於 `action: run`、`phase: implement` 時也可以為 `true`，條件見 research D9。
driver 在換手途中消失時，從最後一筆往回略過 `unavailable`、`interrupted`、`launch-failed`，只要其中有其他工具的嘗試就適用；指紋一律取最後一筆的。
