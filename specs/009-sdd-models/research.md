# Research: sdd-models

日期：2026-12-15。「查證」是在 Linux 開發機上實際執行得到的；「未查證」是沒有執行、留給人工驗收的。

## 查證紀錄

| # | 做法 | 結果 |
|---|---|---|
| E1 | `agy --help`（1.5.31） | 有 `--print`（單次非互動）、`--model`、`--add-dir`、`--dangerously-skip-permissions`、`--print-timeout`（預設不限時） |
| E2 | `agy models` | 結束碼 0；stdout 每行 `<id>\t<顯示名稱>`；需要網路，不呼叫模型 |
| E3 | `copilot --help`（1.0.105） | 有 `--prompt`、`--model`、`--silent`、`--no-ask-user`、`--no-custom-instructions`、`--disable-builtin-mcps`、`--no-auto-update`、`--no-color`；`--allow-all-tools` 是非互動模式的必要參數 |
| E4 | `copilot help permissions` | 檔案存取預設限於目前目錄與系統暫存目錄 |
| E5 | `copilot help config` | 沒有列出模型的子指令；`` `model`: `` 一段以 `- "<id>"` 逐行列出模型 |
| E6 | `file` 檢查兩個執行檔 | `agy` 是原生執行檔；`copilot` 由 npm 安裝，在 Windows 上會是 `.cmd` |
| E7 | `uv run --no-project <腳本>` 於空的暫存目錄 | 可執行，只用標準函式庫時不需下載 |
| E8 | worktree 內 `git rev-parse --path-format=absolute --git-common-dir` | 得到主要 repo 的 `.git`，同一 repo 的所有 worktree 相同 |
| E9 | 合併無關歷史後 `git rev-list --first-parent --max-parents=0 HEAD` | 只得到主線的根 commit；不加 `--first-parent` 會得到兩個 |

**未查證**：沒有實際呼叫 `agy` 或 `copilot` 的模型。這會用掉維護者的額度，而本階段沒有人可以同意（FR-006 的精神）。
因此下列三點由 [quickstart.md](./quickstart.md) 的人工驗收確認：D3 的參數足以讓模型修改檔案並執行指令；工具未登入時的表現；Windows 上的行為。

## 決策

### D1 協調式 skill 加一支腳本

- **Decision**: 對話（說明、挑選、排序、回報）寫在 SKILL.md；偵測、測試、判定、寫檔都在 `sdd_models.py`，輸出 JSON。
- **Rationale**: FR-004 要求由腳本檢查；可測的部分集中在腳本，才能在兩個平台的 CI 驗證（原則 II）。與既有 skill 一致。
- **Alternatives**: 由 Claude 直接啟動工具並寫設定檔：結果無法自動測試，也可能寫入沒有通過的模型。

### D2 測試與寫入是同一個指令

- **Decision**: `apply` 依序測試指定的模型，再由同一個行程把通過的寫入。沒有「直接寫入模型」的指令。
- **Rationale**: 沒有通過的模型就沒有途徑進入設定檔（SC-001）。結束前不寫檔，所以中途終止時設定檔不變（SC-003）。
- **Alternatives**: `test` 與 `save` 分開：要另外保存並驗證測試結果，多一個可以出錯的環節。

### D3 支援的工具與啟動方式

- **Decision**: 工具是腳本內固定的一張表，以 `shutil.which` 找執行檔：

  | 工具 | 可挑選 | 列出模型 | 執行的參數 |
  |---|---|---|---|
  | `agy` | 是 | `agy models` | `--model M --add-dir <工作資料夾> --dangerously-skip-permissions --print <提示>` |
  | `copilot` | 是 | `copilot help config` | `--model M --allow-all-tools --no-ask-user --no-custom-instructions --disable-builtin-mcps --no-auto-update --no-color --silent --prompt <提示>` |
  | `claude` | 否 | 不列 | 不執行 |

- **Rationale**: 只支援維護者舉例的工具（原則 V，不做可調選項）。兩個工具都要略過核可才能無人執行指令；`copilot` 仍保留路徑限制。
  測試的內容由腳本產生，且在新建的暫存資料夾執行。
- **Alternatives**: 可自訂指令的外掛表：目前沒有需要。`agy --mode accept-edits`：從名稱看只核可修改檔案，不足以執行指令。

### D4 `claude` 只顯示、不能挑選

- **Decision**: 列出 `claude` 並標明它永遠是最後的備援，`apply` 不接受它。
- **Rationale**: 滿足 FR-002 的「列出可用的工具」，同時遵守 FR-014；spec 的假設也說 Claude 不必放進清單，010 的 FR-001 則是交給「Claude 以外的模型」。
- **補充**: `agy`、`copilot` 提供的 Claude 模型可以挑選，因為用的是該工具的額度，符合節省 Claude 用量的目的。

### D5 提示很短，內容放在檔案

- **Decision**: 命令列的提示固定為 `Read TASK.md in the current directory and do exactly what it says.`，工作寫在 `TASK.md`。
- **Rationale**: Windows 的 `.cmd` 會經過 `cmd.exe`（E6），換行、引號、`%` 與 `&` 會被改寫，命令列也有長度上限。只用英文字母、空白與句點就沒有這個問題。010 可以沿用同樣的做法。
- **Alternatives**: 以 stdin 傳入：兩個工具的行為沒有一致的文件說明。

### D6 測試的內容與判定

- **Decision**: 在暫存資料夾放 `TASK.md`、`note.txt`、`proof.py`。要求把 `note.txt` 的 `status: pending` 改成 `status: done`，再執行
  `uv run --no-project proof.py`。`proof.py` 把「每次隨機的 nonce＋`note.txt` 內容」的 SHA-256 寫入 `proof.txt`。
  腳本確認工具的結束碼是 0、`note.txt` 恰為預期內容、`proof.py` 沒有被改、`proof.txt` 等於預期的雜湊。換行先正規化，並忽略檔尾換行。
- **Rationale**: 模型無法憑空寫出正確的雜湊，所以雜湊正確代表真的執行過指令；雜湊含修改後的內容，也就證明了順序。不採信模型的文字（US1-4）。
  用 `uv` 是因為它已是本 skill 的前置需求，且兩個平台寫法相同。
- **Alternatives**: 要求模型回報特定字串：只能證明它會回話。

### D7 不存在的模型先以清單擋下

- **Decision**: 取得清單且模型不在其中時，直接判定 `unknown-model`，不啟動工具。`agy` 的清單取不到時判定 `list-failed`；`copilot` 的清單是從說明文字解析的，取不到時照常測試。
- **Rationale**: 工具若遇到不認得的模型時默默改用預設模型，測試會通過，設定檔就記錄了錯誤的模型。`agy models` 是正式的指令，取不到多半代表沒有登入或沒有網路。
- **代價**: `copilot` 說明文字沒列出的模型（含 `auto`）不能使用；更新 `copilot` 後清單會跟著更新。

### D8 逐一測試，每個最多 5 分鐘

- **Decision**: 依優先順序逐一測試，每個上限 300 秒，一次最多 10 個模型；SKILL.md 以背景執行 `apply`。逾時就終止整個行程樹（POSIX 用新 session 的 process group，Windows 用 `taskkill /T /F`）。
- **Rationale**: 未登入的工具可能停在等待登入，必須有上限。最長約 50 分鐘，低於 Bash 背景執行的 2 小時上限。工具的輸出寫到檔案而不是 pipe，殘留的子行程才不會讓腳本卡住。
- **Alternatives**: 同時測試：較快，但同一工具的多個行程可能互相干擾，失敗原因較難判斷。

### D9 設定檔是 `~/.claude/sdd-models.json`

- **Decision**: 單一 JSON 檔，位置以 `Path.home()` 計算，以 `"tool": "sdd-models"` 表示歸屬。格式見 [data-model.md](./data-model.md)。
- **Rationale**: 部署工具也使用 `Path.home() / ".claude"`，且只管理自己紀錄的檔案，更新與移除都不會碰它。陣列順序就是優先順序，不會有重複或跳號的數字。
- **Alternatives**: 放在 skill 資料夾內：會與部署的檔案混在一起。

### D10 專案的辨識方式

- **Decision**: 排除項目記錄專案路徑與主線的根 commit，符合任一項就算排除：
  - 路徑：git 專案取 common dir 的上層（common dir 不叫 `.git` 時取它本身）；非 git 專案取目前目錄。目前目錄或專案路徑等於或位於紀錄的路徑之內就符合。
  - 根 commit：`git rev-list --first-parent --max-parents=0 HEAD`；沒有 commit 或是 shallow clone 時記為 `null`，不比對。
- **Rationale**: 漏判會把不能外傳的程式碼送出去，而且無法復原。只記目前目錄會漏掉 worktree（E8），只記路徑會漏掉搬移與重新 clone。
  用 `--first-parent` 是為了不讓「合併過同一個函式庫」的兩個專案互相影響（E9）。
- **代價**: 同一歷史的 fork 或 clone 會一起被排除。這是偏安全的方向，`check` 會顯示是哪一個項目造成的。
- **無法判斷時**: 目前目錄或上層有 `.git`，但 git 不存在或執行失敗時，回報 `project-unknown`，不當成沒有排除。

### D11 取消排除只移除同一個專案的項目

- **Decision**: `include` 移除路徑相等或根 commit 相同的項目。專案若仍因位於另一個被排除的資料夾內而排除，回報 `still-excluded` 與那個路徑，不移除上層的項目。
- **Rationale**: 移除上層項目會連帶開放其他專案。

### D12 設定檔的衝突與損壞

- **Decision**: 不是一般檔案、不是 JSON 物件或沒有歸屬標記時為 `conflict`，所有指令都不寫入。有歸屬標記但內容無效時為 `invalid`；維護者明確同意後才以 `reset` 備份並重建。
  `reset` 保留仍有效的排除項目、清空模型，並回報捨棄了幾項。
- **Rationale**: FR-015 與原則 III。010 的 FR-011 會請維護者在設定檔損壞時重新執行本 skill，所以要有修復的途徑；默默遺失排除項目則會造成外傳。

### D13 寫入前重新讀取，不加鎖

- **Decision**: `apply` 測試完後重新讀取設定檔，只取代 `models`，再以原子取代寫入。
- **Rationale**: 測試可能長達數十分鐘，期間可能有另一個 session 變更排除項目；重新讀取就不會用舊內容蓋掉它。剩下的是毫秒級的同時寫入，單一使用者不需要鎖。

### D14 憑證與輸出

- **Decision**: 不讀取工具的設定檔或憑證，環境變數原樣傳給工具。失敗時只回報輸出末段（最多 5 行、500 字元），含機密樣式的行先取代。模型名稱以格式與機密樣式檢查。設定檔不存工具的輸出。
- **Rationale**: FR-013、SC-005。機密樣式載入相鄰的 `sdd_grill.py` 使用，與 sdd-drive 相同，不複製第三份。

### D15 供 010 使用的介面

- **Decision**: 設定檔格式是正式介面；另提供不含副作用的 `load_config(home)` 與 `find_exclusion(config, root)`，讓 sdd-drive 以 `importlib` 載入。
- **Rationale**: 排除的判斷與安全有關，只應有一份實作。本 spec 不修改 sdd-drive。

## 實作時的補充決定

| # | 決定 | 理由 |
|---|---|---|
| I1 | `reset` 先把原檔複製成備份，再原子取代設定檔，而不是先改名 | 結果相同，但中途失敗時設定檔不會消失；消失會讓所有專案變成可以使用其他模型 |
| I2 | 備份的時間寫成 `YYYYMMDDTHHMMSSZ`，同名時加上 `-2`、`-3` | Windows 的檔名不能有 `:`；不覆蓋既有的備份（原則 III） |
| I3 | `include` 也移除路徑等於目前目錄的項目，不只是專案路徑 | 先排除非 git 資料夾、之後它才成為某個 repo 的子目錄時，否則永遠無法取消 |
| I4 | 工具的搜尋結果不是絕對路徑時視為沒有找到 | Windows 會先搜尋目前目錄，也就是專案；不能執行專案內同名的檔案 |
| I5 | 列出模型與測試都在暫存資料夾執行 | 工具可能在目前目錄留下檔案，而本 skill 不寫入專案 |
| I6 | 執行 `git` 時移除 `GIT_DIR` 等變數 | 否則會辨識成另一個 repo，可能漏掉排除 |
| I7 | 專案路徑若符合機密樣式，設定檔仍保存原值，輸出時才取代 | 不保存就無法排除這個專案；資料夾名稱不是憑證，且設定檔只在使用者目錄 |
| I8 | 無法以 UTF-8 表示的專案路徑視為 `project-unknown` | 無法寫進 JSON；不能當成沒有排除 |
