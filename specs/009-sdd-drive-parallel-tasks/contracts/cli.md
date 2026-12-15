# Contract: sdd_drive.py 的新增與變更

以 008 的 [contracts/cli.md](../../008-sdd-drive/contracts/cli.md) 為基礎，只列差異。輸出格式、結束碼與機密規則沿用。

## 新指令（只給 implement 子 session 使用）

```text
uv run "$SDD_DRIVE_SCRIPT" batch-start < 候選任務的 JSON
uv run "$SDD_DRIVE_SCRIPT" batch-end [--done T001,T002] [--failed T003] [--interrupted T004]
```

兩者都不取得鎖（driver 持有），只寫 `.specify/sdd-drive/batches.json`。前提：鎖被持有、`driver.phase` 為 `running` 或 `resuming`，
且 `driver.attempt` 是 `outcome: null` 的 `implement` 嘗試；否則 `not-implementing`。spec 與子 session 的模型都取自該嘗試，不由呼叫者指定。

### batch-start

stdin（UTF-8 JSON，依優先順序排列）：

```json
{"tasks": [
  {"id": "T004", "model": "haiku", "files": ["src/a.py", "tests/test_a.py"]},
  {"id": "T005", "model": "inherit", "files": ["src/b.py"]}
]}
```

順序：驗證全部候選 → 關閉較早嘗試留下的批次 → 探測用量 → 計算 `cap` → 依序挑選 → 寫入 → 輸出。驗證失敗時不探測、不寫入。

```json
{
  "batch": 3,
  "remaining_percent": 42.0,
  "cap": 2,
  "launch": [
    {"id": "T004", "model": "haiku", "files": ["src/a.py", "tests/test_a.py"]},
    {"id": "T005", "model": "inherit", "files": ["src/b.py"]}
  ],
  "deferred": [{"id": "T006", "why": "cap"}]
}
```

- `launch` 至少一筆。`why` 為 `file-conflict`（與 `launch` 中的任務衝突）或 `cap`（已達上限）；兩者皆成立時為 `file-conflict`。
- `remaining_percent: null` 代表查不到（`cap` 為 2）；`cap: null` 代表不設上限。
- `model` 與子 session 同級時正規化為 `inherit`。

### batch-end

open 批次的每個任務 MUST 恰好出現一次。輸出：

```json
{"batch": 3, "done": ["T004", "T005"], "failed": [], "interrupted": [], "warnings": [], "next": "continue"}
```

`next` 為 `stop` 的條件：`failed` 不為空，或 `warnings` 含 `branch-changed`；其餘為 `continue`。

### 新的 `reason`

| 結束碼 | `reason` | 指令 | 意義 |
|---|---|---|---|
| 1 | `not-implementing` | 兩者 | 目前沒有執行中的 implement 子 session |
| 1 | `batch-input` | 兩者 | 輸入不合格；`detail` 為下表的代碼，`tasks` 列出有問題的編號 |
| 1 | `batch-open` | `batch-start` | 上一批還沒 `batch-end` |
| 1 | `batch-stopped` | `batch-start` | 這次嘗試已有失敗的任務或分支被改變，不得再開始 |
| 1 | `no-batch` | `batch-end` | 沒有 open 的批次 |
| 3 | `batches-unreadable` | 兩者 | `batches.json` 無法讀取 |

| `detail` | 意義 |
|---|---|
| `bad-json` | 不是規定的 JSON 結構，或 `tasks` 為空 |
| `duplicate` | 同一編號出現一次以上 |
| `unknown-task` | tasks.md 沒有這個任務（`batch-end`：不在這一批） |
| `already-done` | 任務已勾選 |
| `not-parallel` | 任務沒有標 `[P]` |
| `bad-files` | `files` 為空、含絕對路徑或 `..`、指向 `.specify/` 或任何 spec 的 `tasks.md`、或命中機密樣式（不回傳值） |
| `bad-model` | 不是 `inherit`、`haiku`、`sonnet`、`opus` |
| `model-too-strong` | 強於子 session 的模型，或子 session 的家族無法判定而不是 `inherit` |
| `missing-result` | `batch-end` 沒有涵蓋這一批的所有任務 |

## 用量探測

以 008 的 `claude` 指令（含 `SDD_DRIVE_CLAUDE`）執行，提示由 stdin 傳入，逾時 60 秒：

```text
claude -p --model haiku --output-format stream-json --verbose --no-session-persistence
       --tools "" --setting-sources "" --strict-mcp-config --system-prompt "Reply OK."
```

只讀 `rate_limit_event.rate_limit_info.unifiedWindows.five_hour` 的 `utilization` 與 `status`；其餘輸出不保存。任何失敗都是「查不到」，不是錯誤。

## driver（`_drive`）的變更，只限 implement

1. 啟動前：關閉較早嘗試留下的 open 批次，寫入這次嘗試的 `run`。
2. 啟動參數加上 `--agents <JSON>`（[skill.md](./skill.md) 的 `sdd-task`）。
3. 子 session 的環境加上 `SDD_DRIVE_SCRIPT`（本腳本的絕對路徑，不寫入檔案與輸出），並移除 `CLAUDE_CODE_SUBAGENT_MODEL`、`CLAUDE_CODE_SUBAGENT_MODEL_FORCE`。
4. 結束後：計算 `unbatched`；仍 open 的批次關閉，沒有結果的任務記為 `interrupted`。

`batches.json` 無法讀取時，driver 不覆寫它，照常執行子 session。plan、tasks、check 的啟動參數與環境不變。結果分類與檢查（008 D4）不變。

## 輸出的變更

| 位置 | 新增 |
|---|---|
| `run`、`watch` 的 `attempts[]`；`status` 的 `last_attempt`；`finalize` | `batches`、`unbatched` |

- `batches`：該嘗試的批次，每筆 `{"id", "remaining_percent", "cap", "tasks": [{"id", "model", "result"}], "warnings"}`；不是 implement 時 `[]`；`batches.json` 無法讀取時 `null`。
- `unbatched`：任務編號清單；不是 implement 或無法得知時 `null`。

`clear` 另外刪除 `batches.json`（清除後嘗試的編號會重新開始，舊紀錄會對應錯誤）。
