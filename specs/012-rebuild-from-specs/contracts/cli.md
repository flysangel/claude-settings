# Contract: `sdd_rebuild.py`

```text
uv run sdd_rebuild.py check [--old <path>]
uv run sdd_rebuild.py files [--old <path>] [--scope <path>]...
uv run sdd_rebuild.py show <path> [--old <path>] [--lines <from>-<to>]
uv run sdd_rebuild.py save [--refresh-source]                    # 完整進度由 stdin 輸入
uv run sdd_rebuild.py preview
uv run sdd_rebuild.py claim <feature id> [--dir <specs/name>]
uv run sdd_rebuild.py verify
uv run sdd_rebuild.py focus
uv run sdd_rebuild.py clear
```

## 共同規則

- 在新專案的根目錄執行；stdout 是一個 JSON 物件（UTF-8、LF），路徑以 `/` 分隔。
- 離開碼：`0` 成功；`1` 拒絕；`3` 前提不成立。失敗時有 `error`（一句英文）與 `reason`。不使用 `2`。
- 任何指令都不寫入舊專案。會寫入的只有 `save`、`claim`、`clear`（`.specify/sdd-rebuild/`）與 `focus`（`.specify/feature.json`）。
- `--old` 重複出現或不明參數為 `usage`。省略 `--old` 時使用進度中的 `old_project`。
- 需要相鄰的 sdd-grill；缺少時為 `dependency`（3）。不需要 sdd-export。
- 輸出從不包含疑似機密的值，只有路徑與行號。
- `.specify/sdd-rebuild/` 有不是自己建立的檔案時，會寫入的指令回報 `conflict`，不寫入也不刪除。

## check

唯讀。輸出新專案的 `speckit`、`missing`、`constitution`（`missing`、`template`、`written`）、`specs`、`numbering`；
`old`（data-model 的 OldProject）；`progress`（`none`、`present`、`conflict`、`unreadable`、`outdated`）、`saved`（進度，`source` 的
`text` 省略）、`changed`（中斷期間新專案的變動）、`source_changed`（與快照不同或消失的舊文件）、`next`。

`next.step`：`start`、`decide`、`constitution`、`review-constitution`、`specify`、`claim`、`review`、`focus`、`clear`；
針對功能的步驟附 `feature`，`claim` 附 `candidates`。

| reason | 離開碼 | 情況 |
|---|---|---|
| `speckit-missing`、`speckit-incomplete` | 3 | 新專案沒有或缺少 Spec Kit 的檔案 |
| `old-required` | 3 | 沒有 `--old`，也沒有進度 |
| `old-missing`、`old-not-folder`、`old-empty` | 3 | 路徑不存在、不是資料夾、沒有可讀檔案 |
| `same-project`、`old-inside-new`、`new-inside-old` | 3 | 新舊是同一目錄或互為上下層 |
| `progress-unreadable`、`progress-outdated` | 3 | 進度損壞，或由舊版寫入（schema 1） |
| `old-mismatch` | 1 | 進度屬於另一個舊專案 |

依表中由上到下回報第一個。已有進度時，舊專案無法存取不算失敗，由 `old.state` 表示。

## files

列出範圍內可讀的檔案；正規文件一律包含。輸出 `scope`、`too_large`、`files: [{path, bytes, masked}]`、`skipped`、`secret_files`。
`too_large` 為 `true` 時 `files` 只含正規文件。範圍不存在、在專案外或被排除時為 `usage`（1）。舊專案不可用時使用 check 的 `old-*` reason（3）。

## show

印出舊專案的一個檔案：`path`、`from`（`snapshot` 或 `old`）、`lines`（總行數）、`range`、`text`、`withheld`（被遮蔽的行號）。
路徑是快照中的正規文件時讀快照，否則讀舊專案。遮蔽的行換成 `[line N withheld: looks like a secret]`，行號不變。
不是 `files` 會列出的檔案為 `not-readable`（1），附排除類別；機密檔不會被開啟。

## save

讀取完整進度、驗證、原子寫入。第一次會取得快照。腳本負責的欄位不論輸入什麼都忽略。

成功輸出：`saved`、`phase`、`snapshot`（`created`、`kept`、`refreshed`）、`baseline`（這次是否記錄基準）。

| reason（離開碼 1） | 情況 |
|---|---|
| `invalid` | 格式或規則不符；`path` 指出欄位，確認時 `errors: [{check, path, detail}]` |
| `secret` | 內容疑似機密；只有 `path` |
| `frozen` | 改動已確認的內容、確認後使用 `--refresh-source`，或新專案已有這次產生的文件（不論是否已記錄）時退回 `deciding` |
| `source` | 舊專案無法存取，無法取得快照或檢查新增的依據 |
| `conflict`、`os-error` | 進度資料夾有不明檔案；無法寫入 |

## preview

唯讀。以確認時的規則檢查目前的進度。輸出 `ok`、`errors`、`summary`：`kept`、`modified`、`merged`、`dropped`、`doubts`、
`constitution`（action）、`order`（每個功能的標題、來源、相依、`existing_spec`）、`scope`、`language`。不符時為 `invalid`（1）。

## claim

需要已確認的進度。記錄 `speckit-specify` 剛為該功能建立的資料夾。

| reason（離開碼 1） | 情況 |
|---|---|
| `no-progress` | 沒有已確認的進度 |
| `not-next` | 不是下一個要產生的功能 |
| `none` | 沒有新的 spec 資料夾 |
| `ambiguous` | 有多個候選，需以 `--dir` 指定 |
| `mismatch` | 候選不是 `feature.json` 指向的資料夾 |
| `secret` | 資料夾名稱符合機密樣式，無法記錄 |

## verify 與 focus

`verify` 唯讀，檢查：既有的 constitution 與 spec 未被改動、每個功能都有 spec、編號遞增且符合相依、全部比對過。
輸出 `ok`、`failures`、`constitution`、`specs`（依順序的功能與位置）、`unexpected`。不符時為 `mismatch-documents`（1）。

`focus` 先做相同的檢查，通過才把 `feature.json` 的 `feature_directory` 指向這次產生的第一份 spec；
沒有產生新的 spec 時不改動。輸出 `feature_directory`、`previous`、`changed`。重複執行結果相同。

## clear

只移除自己建立的進度檔，空資料夾一併移除；不動其他檔案。輸出 `cleared`。
