# Contract: sdd_drive.py 的變更

只列出與 [008 的 cli.md](../../008-sdd-drive/contracts/cli.md) 不同的部分。沒有設定檔時，除了新增的欄位，行為與 008 相同。
資料格式見 [data-model.md](../data-model.md)，理由見 [research.md](../research.md)。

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

## `status`

新增 `external`、`next.external`、`next.repair`，見 data-model。

## driver

1. 啟動其他模型前重新讀取設定檔與排除狀態，找出第一個還沒在這次 `run` 試過的模型（research D7）。
2. 記下判定用的基準：受保護檔案的雜湊（research D12）、任務編號、HEAD、分支、remote-tracking refs、檔案雜湊。
3. 寫入 `worker-brief.md`，刪除舊的 `worker-report.json`。
4. 以 `sdd_models.model_args` 的參數與固定提示在專案根目錄啟動，環境變數加上 push 的阻擋（research D11）。stdin 是空裝置，輸出寫到系統暫存目錄的檔案。
5. 依 research D6 的時限等待，逾時就終止整個行程樹。
6. 依 research D5 判定並寫入嘗試，刪除兩個工作檔案與輸出檔。
7. `unavailable` 時換手，否則結束。Claude 的嘗試完全依 008 執行。

driver 不把工具的說法當成完成的依據，也不 commit。

## `run` 與 `watch` 的輸出

`attempts[]` 新增 `tool` 與 `handover`。`counts_as_failure` 對 `unavailable` 為 `false`。

## 測試用的環境變數

- `SDD_DRIVE_TOOLS`：JSON 物件，鍵為 `agy`、`copilot`，值為非空的字串陣列；沒有列出的工具視為找不到。格式不符為 `usage`。
- `SDD_DRIVE_TEST_TIMING`：可另有 `idle_seconds` 與 `worker_seconds`。

SKILL.md 不提及兩者。

## `sdd_models.py`

`model_args(tool, command, model, folder, prompt=PROMPT)`：新增有預設值的參數，009 的指令介面與行為不變。
sdd-drive 另使用 `load_config`、`find_exclusion`、`ProjectUnknown`、`find_tools`、`kill_tree` 與 `output_tail`。
