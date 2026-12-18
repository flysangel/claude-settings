# Data Model: sdd-models

## 設定檔 `~/.claude/sdd-models.json`

每台機器一份，UTF-8、LF、縮排 2、結尾換行，以同資料夾的暫存檔原子取代。

```json
{
  "tool": "sdd-models",
  "schema": 1,
  "updated_at": "2026-12-15T08:00:00Z",
  "models": [
    {"tool": "agy", "model": "example-model", "tested_at": "2026-12-15T08:00:00Z"}
  ],
  "excluded": [
    {"path": "<專案的絕對路徑>", "root_commit": "<40 或 64 位十六進位，或 null>", "added_at": "2026-12-15T08:00:00Z"}
  ]
}
```

| 欄位 | 規則 |
|---|---|
| `tool` | 固定為 `sdd-models`，表示歸屬 |
| `schema` | 整數 `1`；其他值視為無效 |
| `updated_at`、`tested_at`、`added_at` | UTC，`YYYY-MM-DDTHH:MM:SSZ` |
| `models` | 陣列順序即優先順序，第一個最優先；可以是空的（等於全用 Claude）；最多 10 個；`tool`＋`model` 不重複 |
| `models[].tool` | `agy` 或 `copilot` |
| `models[].model` | 符合 `[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}`，且不符合機密樣式 |
| `excluded[].path` | 絕對路徑；以 `os.path.normcase` 後的值比較，不重複 |
| `excluded[].root_commit` | 主線的根 commit，或 `null` |

多出或缺少欄位都視為無效。檔案內沒有憑證，也沒有工具的輸出。

## 設定檔的狀態

| 狀態 | 條件 | 可以做的事 |
|---|---|---|
| `absent` | 檔案不存在 | 全部（`reset` 除外） |
| `valid` | 有歸屬標記且符合上表 | 全部（`reset` 除外） |
| `invalid` | 有歸屬標記，但不符合上表 | 只有 `check` 與 `reset` |
| `conflict` | symlink、不是一般檔案、不是 JSON 物件，或沒有歸屬標記 | 只有 `check` |

| 事件 | 變化 |
|---|---|
| `apply` 至少一個通過 | 以通過的模型取代 `models`；`excluded` 不變 |
| `apply` 全部失敗、被終止 | 不變；`absent` 時不建立檔案 |
| `exclude` | 加入項目；`absent` 時建立 `models` 為空的檔案；已有同路徑的項目時不寫入 |
| `include` | 移除同一專案的項目；沒有項目時不寫入 |
| `reset` | 原檔改名為 `sdd-models.json.<UTC 時間>.bak`，寫入空的 `models` 與仍有效的 `excluded` |

## 專案的身分

由目前目錄（或 `--project`）計算，不保存：`cwd`（真實路徑）、`path`、`root_commit`。算法與符合的條件見 [research.md](./research.md) D10。

## 測試結果（只輸出、不保存）

| 欄位 | 說明 |
|---|---|
| `tool`、`model` | 測試的對象 |
| `passed` | 是否通過 |
| `code` | 通過時為 `null`，否則為下表的值 |
| `output_tail` | 工具輸出的末段，已取代機密；沒有啟動工具時為 `null` |
| `seconds` | 花費的整數秒數 |

| `code` | 意義 |
|---|---|
| `tool-missing` | 找不到工具 |
| `list-failed` | 無法取得 `agy` 的模型清單，可能沒有登入或沒有網路 |
| `unknown-model` | 模型不在工具的清單中 |
| `launch-failed` | 無法啟動工具 |
| `timeout` | 超過 300 秒，已終止 |
| `exit-code` | 工具以非 0 結束 |
| `file-not-edited` | `note.txt` 不是預期的內容 |
| `command-not-run` | `proof.txt` 不存在或不正確，或 `proof.py` 被改過 |

判定依表中的順序，回報第一個符合的。
