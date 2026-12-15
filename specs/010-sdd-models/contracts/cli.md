# Contract: sdd_models.py 的指令介面

```text
uv run <skill>/scripts/sdd_models.py check                                設定、目前專案的狀態、可用的工具與模型（只讀）
uv run <skill>/scripts/sdd_models.py apply --model <tool>/<model> ...     依優先順序測試，寫入通過的模型
uv run <skill>/scripts/sdd_models.py exclude [--project <path>]           把專案標記為只用 Claude
uv run <skill>/scripts/sdd_models.py include [--project <path>]           取消標記
uv run <skill>/scripts/sdd_models.py reset                                備份並重建無效的設定檔
```

在專案內的目前目錄執行；沒有 `--project` 時使用目前目錄。`--model` 可重複，先後就是優先順序，以第一個 `/` 分開工具與模型。
資料格式見 [data-model.md](../data-model.md)，理由見 [research.md](../research.md)。

## 共通

- stdout 只有一個 JSON 物件（UTF-8、LF、縮排 2、`ensure_ascii=False`、結尾換行）。訊息為英文。
- 失敗時有 `error`（一句英文）與 `reason`（下表），`error` 也寫到 stderr。
- 只寫 `~/.claude/sdd-models.json`、它的備份與暫存檔，以及系統暫存目錄內自己建立的資料夾（結束時刪除）。不寫入專案。
- 不安裝工具、不登入、不讀取憑證、不啟動 `claude`。
- `check` 會執行 `agy models` 與 `copilot help config`，各以 60 秒為限，不呼叫模型。
- 以 `importlib` 載入 `<skill>/../sdd-grill/scripts/sdd_grill.py` 取得機密樣式。

| 結束碼 | `reason` | 指令 | 意義 |
|---|---|---|---|
| 0 | | 全部 | 成功；`apply` 至少一個模型通過 |
| 1 | `usage` | 全部 | 參數錯誤，含模型重複、超過 10 個、工具不能挑選、模型名稱格式不符 |
| 1 | `all-failed` | `apply` | 全部失敗，設定檔不變；`results` 仍列出每個原因 |
| 1 | `project-unknown` | `exclude`、`include` | 無法辨識專案 |
| 1 | `still-excluded` | `include` | 仍因 `excluded_by` 的項目而排除；屬於這個專案的項目已移除 |
| 1 | `nothing-to-reset` | `reset` | 設定檔不是 `invalid` |
| 1 | `os-error` | 全部 | 無法讀寫；原設定檔不變 |
| 3 | `conflict` | `check` 以外 | 設定檔的位置有不是本 skill 建立的檔案 |
| 3 | `invalid` | `apply`、`exclude`、`include` | 設定檔內容無效 |
| 3 | `dependency` | 全部 | 缺少相鄰的 sdd-grill |

## `check`

設定檔是 `conflict` 或 `invalid` 時仍以 0 結束，由 `config.state` 表示。

```json
{
  "config": {"state": "valid", "path": "...", "updated_at": "...", "models": [], "excluded": []},
  "project": {"state": "known", "path": "...", "excluded": false, "excluded_by": null},
  "tools": [
    {"name": "agy", "found": true, "selectable": true, "models": [{"id": "...", "name": "..."}], "models_error": null},
    {"name": "copilot", "found": false, "selectable": true, "models": [], "models_error": null},
    {"name": "claude", "found": true, "selectable": false, "models": [], "models_error": null}
  ],
  "selectable_found": 1
}
```

- `config.state` 不是 `valid` 時，`updated_at` 為 `null`，`models` 與 `excluded` 為空。
- `project.state` 是 `known` 或 `unknown`；`unknown`，或 `config.state` 是 `conflict`、`invalid` 時，`excluded` 為 `null`（不知道），不是 `false`。
- `tools` 固定列出三個、順序固定。`models_error` 是一句英文；清單取不到不算指令失敗。
- 標為找到只代表在 `PATH` 上，不代表已登入。

## `apply`

先檢查參數與設定檔，任何一項不符就不啟動工具。之後逐一測試，測試完重新讀取設定檔再寫入；這時若已變成 `conflict` 或 `invalid`，以該 `reason` 結束，不寫入。

```json
{"results": [{"tool": "agy", "model": "...", "passed": true, "code": null, "output_tail": null, "seconds": 21}],
 "written": true, "models": [{"tool": "agy", "model": "...", "tested_at": "..."}]}
```

測試開始之後的每種結束都輸出 `results`。`written` 為 `false` 時 `models` 是檔案中原本的清單；讀不到時為空。

## `exclude`、`include`、`reset`

- `exclude`、`include` 輸出 `{"project": {...}, "changed": true}`，`project` 的形狀與 `check` 相同。重複執行時 `changed` 為 `false`，檔案不變。
- `include --project` 可以指定已不存在的路徑，用來移除舊的項目。`exclude --project` 的路徑必須是存在的資料夾，否則為 `usage`。
- `reset` 輸出 `{"backup": "...", "excluded": [...], "dropped_exclusions": 0}`。`excluded` 不是陣列、無法計數時，`dropped_exclusions` 為 `null`。

## 供 sdd-drive（011）載入的函式

載入腳本沒有副作用。

| 函式 | 行為 |
|---|---|
| `load_config(home) -> (state, config \| None)` | `state` 是 data-model 的四種狀態；只有 `valid` 時有 `config` |
| `find_exclusion(config, root) -> dict \| None` | 回傳造成排除的項目；沒有排除時為 `None`；無法辨識專案時拋出 `ProjectUnknown`，呼叫端 MUST NOT 當成沒有排除 |
