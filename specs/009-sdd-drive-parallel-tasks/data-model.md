# Data Model: sdd-drive 平行執行任務

只列出 008 的 [data-model.md](../008-sdd-drive/data-model.md) 之外新增或改變的部分。理由見 [research.md](./research.md)。

## 檔案

| 檔案 | 寫入者 | 說明 |
|---|---|---|
| `.specify/sdd-drive/batches.json` | driver（子 session 開始前、結束後）、`batch-start`、`batch-end`；`clear` 刪除它 | 批次紀錄；不入庫；原子寫入；暫存檔名樣式同 `state.json` |

`batches.json` 與它的暫存檔加入本 skill 自己的檔案清單，所以不會被判為 `conflict`。`state.json` 的結構不變。

## batches.json

```json
{
  "tool": "sdd-drive",
  "schema": 1,
  "runs": [{"attempt": 7, "parallel_open": ["T004", "T005", "T006"], "unbatched": []}],
  "batches": [
    {
      "id": 1,
      "attempt": 7,
      "started_at": "2026-12-15T07:10:00Z",
      "ended_at": "2026-12-15T07:18:30Z",
      "remaining_percent": 62.0,
      "cap": 5,
      "head": "<commit>",
      "branch": "001-alpha",
      "tasks_hash": "sha256:…",
      "tasks": [
        {"id": "T004", "model": "haiku", "files": ["src/a.py", "tests/test_a.py"], "result": "done"},
        {"id": "T005", "model": "inherit", "files": ["src/b.py"], "result": "failed"}
      ],
      "warnings": []
    }
  ]
}
```

### run（每個 implement 嘗試一筆）

| 欄位 | 規則 |
|---|---|
| `attempt` | `state.json` 中嘗試的 `id`；不重複 |
| `parallel_open` | 子 session 開始前未勾選且標 `[P]` 的任務編號 |
| `unbatched` | 子 session 結束後，`parallel_open` 中已勾選但不在這次嘗試任何批次的編號；尚未結束或 driver 消失時為 `null` |

### batch

| 欄位 | 規則 |
|---|---|
| `id` | 正整數，整個檔案內遞增 |
| `attempt` | 所屬的嘗試 |
| `started_at`、`ended_at` | UTC；進行中 `ended_at` 為 `null` |
| `remaining_percent` | 0–100 的數字；查不到時 `null` |
| `cap` | 正整數；`null` 代表不設上限 |
| `head`、`branch` | 開始時的 HEAD 與分支；不是 git repository 時 `null` |
| `tasks_hash` | 開始時 `tasks.md` 的雜湊 |
| `tasks` | 至少一筆；`cap` 不為 `null` 時數量不超過它；檔案互不衝突 |
| `tasks[].model` | `inherit`、`haiku`、`sonnet`、`opus`；不強於該次嘗試的模型 |
| `tasks[].files` | 至少一個；專案相對路徑，以 `/` 分隔 |
| `tasks[].result` | `null`（進行中）、`done`、`failed`、`interrupted` |
| `warnings` | `head-moved`、`branch-changed`、`tasks-changed` 的子集合 |

讀取時驗證結構；不合格視為無法讀取。`files` 命中機密樣式的候選在寫入前就拒絕。

### 狀態轉移

```text
（無） --batch-start--> open（ended_at: null）
open --batch-end--> closed（每個任務都有 result）
open --子 session 結束，或較早的嘗試留下而開始新的嘗試--> closed（沒有結果的任務記為 interrupted）
```

- 同時最多一個 open 的批次。
- 同一個 `attempt` 有任何 `failed` 或 `branch-changed` 後，不能再開始批次。

## 上限的計算

| `remaining_percent` | `cap` |
|---|---|
| ≥ 80 | `null` |
| ≥ 50 且 < 80 | 5 |
| ≥ 30 且 < 50 | 2 |
| < 30 | 1 |
| `null`（查不到） | 2 |

## 可平行任務的判定

tasks.md 的任務行（008 的 `TASK_LINE`）在編號之後緊接 `[P]`，例如 `- [ ] T012 [P] [US1] …`。描述文字中其他位置的 `[P]` 不算。

## 檔案衝突

路徑正規化（`\` 換成 `/`、去掉開頭的 `./`、合併重複的 `/`、去掉結尾的 `/`）後轉小寫比較；兩個路徑相同，或其中一個是另一個的上層目錄時為衝突。
