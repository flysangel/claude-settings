# Contract: sdd_drive.py 的變更

只列出與 [008](../../008-sdd-drive/contracts/cli.md)、[009](../../009-sdd-drive-parallel-tasks/contracts/cli.md) 不同的部分。
沒有設定檔時，除了新增的輸出欄位，行為不變。資料格式見 [data-model.md](../data-model.md)，D 編號見 [research.md](../research.md)。

```text
run --spec <dir> --phase implement --external --model <Claude 模型> --reason <text>
```

- `--external`：先依設定檔的順序使用其他模型，全都不能用時以 `--model` 的 Claude 模型接手。
- `--external` 與其他 `--phase`、`--resume` 或 `--fresh` 並用時為 `usage`。

## 新的 `reason`

| 結束碼 | `reason` | 指令 | 意義 |
|---|---|---|---|
| 1 | `external-not-allowed` | `run` | 帶 `--external`，但 `next.external.allowed` 不是 `true` |
| 3 | `models-invalid` | `status`、`run`、`test` | 設定檔是 `invalid`、`conflict` 或無法讀取 |
| 3 | `models-dependency` | `status`、`run`、`test` | 有設定檔，但缺少相鄰的 sdd-models |

- `status` 只在 `next.action` 是 `run`、`resume` 或 `test` 時回報後兩者，並輸出完整的 `status` 內容；其他時候以 0 結束，狀態在 `external.config`。
- `run`、`test` 在取得鎖之後，且在切換分支、修改 `feature.json` 與紀錄之前檢查。
- 沒有設定檔時不載入 `sdd_models.py`。
- `batch-start`、`batch-end` 在目前的嘗試不是 `claude` 時為 `not-implementing`。

## driver：其他模型的嘗試

1. 重新讀取設定檔與排除狀態（D14），確認工具與模型清單（D5）。
2. 挑選候選（D3）；需要時執行「列檔案」（D4）。這次執行改變了專案時，判為 `unexpected-files`。
3. 再次檢查設定檔與排除，查詢用量並算出上限（D6），寫入批次紀錄。
4. 記下基準：受保護檔案的雜湊（D10）、tasks.md 的內容、HEAD、分支、remote-tracking refs、檔案雜湊。
5. 為每個任務寫入 `brief.md`，在專案根目錄同時啟動，環境依 D11。stdin 是空裝置，輸出寫到系統暫存目錄的檔案。
6. 等待全部結束；各自依 D8 的時限終止。一個任務失敗不會終止其他任務。
7. 依 D7 判定每個任務，依 D9 檢查、勾選並 commit，寫入批次結果。
8. 回到第 2 步，或依 data-model 結束、換手。

勾選只把該任務那一行的 `[ ]` 改成 `[X]`，其他位元組（含換行）不變。Claude 的嘗試完全依 008 與 009 執行。driver 不 push。

用量查詢是 `agy usage --json`，60 秒為限，只讀 `command.data.groups[].buckets[]` 的 `id` 與 `remaining_fraction`，其餘輸出不保存。任何失敗都是查不到，不是錯誤。

## 輸出的變更

| 位置 | 變更 |
|---|---|
| `status` | 新增 `external`、`next.external`、`next.repair` |
| `run`、`watch` 的 `attempts[]` | 新增 `tool`、`handover`；`unavailable` 的 `counts_as_failure` 為 `false` |
| `batches[].tasks[]`（所有輸出批次的地方） | 新增 `tool`、`code`；其他工具時 `model` 是該嘗試的模型，不是 `inherit` |
| `finalize`、`status` 的 `running_attempt` 與 `last_attempt` | 新增 `tool`；`last_attempt` 另有 `handover` |

## 測試用的環境變數

- `SDD_DRIVE_TOOLS`：JSON 物件，鍵為 `agy`、`copilot`，值為非空的字串陣列；沒有列出的工具視為找不到。格式不符為 `usage`。
- `SDD_DRIVE_TEST_TIMING`：可另有 `start_seconds` 與 `task_seconds`（後者也用於「列檔案」）。

SKILL.md 不提及兩者。

## `sdd_models.py`

`model_args(tool, command, model, folder, prompt=PROMPT)`：新增有預設值的參數，010 的指令介面與行為不變。
sdd-drive 另使用 `load_config`、`find_exclusion`、`ProjectUnknown`、`find_tools`、`list_models`、`kill_tree` 與 `output_tail`。
