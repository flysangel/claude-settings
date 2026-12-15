# Research: sdd-drive 使用其他模型

日期：2026-12-15。「008 D?」「009 D?」指 `specs/008-sdd-drive/research.md` 與 `specs/009-sdd-models/research.md` 的決策。

## 查證紀錄

| # | 做法 | 結果 |
|---|---|---|
| E1 | 讀 `sdd_drive.py` | 子 session 由 driver 啟動；一次 `run` 可包含多筆嘗試（自動接續），`watch` 會一併回報。換手可用同一個機制 |
| E2 | 讀 `sdd_drive.py` 的 `spec_state` | 任務全部勾選後，下一步只會是 `test` 或 `check`，不會回到 `implement`，所以 FR-008 在測試不通過時需要新規則（D8） |
| E3 | 讀 `validate_attempt` | `state.json` 的鍵必須完全相符，加欄位就需要處理舊紀錄（D10） |
| E4 | `agy --help`（1.5.31）、`copilot --help`（1.0.105） | 都有單次非互動模式與 `--model`；只有 `agy` 有 `--json-schema`；看到的說明文字沒有結束碼的意義 |
| E5 | `copilot help permissions` | 檔案存取限於目前目錄與系統暫存目錄；`--deny-tool` 優先於 `--allow-all-tools`，官方範例有 `shell(git push)` |
| E6 | `git -c url.<不存在的位址>.pushInsteadOf=<origin 的 URL> remote get-url --push origin`（2.43.0） | push 位址被改寫，fetch 位址不變。只查詢位址，沒有執行 push |
| E7 | 讀 `speckit-implement` 的 SKILL.md（前 150 行） | 內容是一般的英文步驟，沒有只有 Claude 才有的工具；有未勾選的 checklist 時會停下來提問 |

**未查證**：沒有實際呼叫 `agy` 或 `copilot` 的模型，因為會用掉維護者的額度，而本階段沒有人可以同意。
以環境變數設定 E6、以及 push 確實失敗，也沒有執行過，由實作的自動測試對暫存的本機 repo 驗證。
兩個工具在登入過期、額度用完時的結束碼與輸出、能否讀取被 git 忽略的檔案，由 [quickstart.md](./quickstart.md) 的人工驗收確認。
D5 猜錯時的結果是改用 Claude 或停止，不會把未完成的工作當成完成。

## 決策

### D1 主 session 判斷性質，腳本決定能不能用

- **Decision**: `run` 新增旗標 `--external`，只用於 implement：「先用設定檔中的模型，`--model` 是全都不能用時接手的 Claude 模型」。
  主 session 只判斷工作是否為機械性的；是否允許由腳本決定，不允許時以 `external-not-allowed` 拒絕。模型與順序由腳本讀設定檔，不由主 session 指定。
- **Rationale**: 性質需要判斷（FR-003）；排除、先前失敗與順序是確定的規則，放在腳本才不會被略過，也能在兩個平台測試（FR-004、FR-009）。
- **Alternatives**: 讓主 session 以 `--model agy/x` 指定：可能略過順序與排除，全都不能用時也要等主 session 醒來。

### D2 換手在同一個 driver 內完成

- **Decision**: driver 依序嘗試，每個模型記一筆嘗試；不能用就試下一個，最後以 `--model` 啟動 Claude。每個模型在一次 `run` 中最多試一次。
- **Rationale**: FR-002、SC-003：維護者不在時也會繼續，主 session 剛好遇到用量上限也不受影響。沿用自動接續已有的「一個 driver 多筆嘗試」（E1）。
  Claude 接手後照 008 的規則，包括用量上限的自動接續。
- **Alternatives**: 由主 session 逐次重新 `run`：多出數個回合，也多用 Claude 用量，與本功能的目的相反。

### D3 啟動方式沿用 009 測試過的參數

- **Decision**: 參數取自 `sdd_models.py` 的 `model_args`，替它加一個有預設值的 `prompt` 參數，009 的行為不變。`copilot` 另加 `--deny-tool=shell(git push)`。
  工具位置用 `find_tools`，終止行程樹用 `kill_tree`，輸出末段用 `output_tail`。
- **Rationale**: 009 測試通過的參數就是實際使用的參數，只有一份實作。`--deny-tool=…` 含空白，Windows 會加上引號，括號不會被 `cmd.exe` 解讀。
- **代價**: `--no-custom-instructions` 使 `copilot` 不會自動讀專案的指示檔，由工作說明要求它讀（D4）。`agy` 沒有路徑限制，與 009 D3 相同。
- **Alternatives**: 在 sdd-drive 另寫一張參數表：兩份會不一致，測試通過就不再代表能用。

### D4 工作說明與回報用專案內不入庫的檔案

- **Decision**: 命令列提示固定為 `Read .specify/sdd-drive/worker-brief.md and do exactly what it says.`。driver 寫入 `worker-brief.md`，
  並要求模型最後寫 `worker-report.json`（結構同 008 的回報）。嘗試結束後 driver 刪除兩者。
  工作說明要求模型讀 `.claude/skills/speckit-implement/SKILL.md` 並照做、讀專案的 `CLAUDE.md` 與 `AGENTS.md`，且 checklist 有未勾選的項目時直接繼續（E7）。
- **Rationale**: 短提示避開 `cmd.exe` 的特殊字元與長度上限（009 D5）。`.specify/sdd-drive/` 已被忽略，所以不會被誤 commit，也不受 `copilot` 的路徑限制。
  implement 仍依 Spec Kit 的步驟進行，符合 008 FR-006 與原則 I。
- **代價**: 工具若拒絕讀被忽略的檔案，會判為不能用並由 Claude 接手；人工驗收 1 會發現。
- **Alternatives**: 放在系統暫存目錄：提示要帶路徑，Windows 上可能含空白與特殊字元。用 `--json-schema` 取得回報：`copilot` 沒有（E4）。
  把使用者的 `~/.claude/CLAUDE.md` 交給工具：那是私人內容，不傳給其他廠商。

### D5 區分「不能用」與「做失敗」

- **Decision**: 工具結束後，由上而下取第一個成立的：

  | # | 條件 | 結果 | `detail.code` |
  |---|---|---|---|
  | 1 | 任務被刪除、受保護的檔案改變、git 歷史或分支改變、remote-tracking refs 改變 | 做失敗 | `tasks-removed`、`protected-changed`、`history-rewritten`、`pushed` |
  | 2 | 回報的 `status` 是 `failed` | 做失敗 | `child-failed` |
  | 3 | 任務全部勾選，且沒有未提交的變更 | 完成 | |
  | 4 | 有回報檔（內容無效也算） | 做失敗 | `tasks-unfinished`、`uncommitted` |
  | 5 | 因時限被終止 | 有改變專案：做失敗；沒有：不能用 | `worker-timeout`；`no-progress` |
  | 6 | 結束碼不是 0 | 不能用 | `exit-code` |
  | 7 | 專案沒有任何改變 | 不能用 | `no-work` |
  | 8 | 輸出末段符合額度或登入的固定字樣 | 不能用 | `limit-text` |
  | 9 | 其他 | 做失敗 | `tasks-unfinished`、`uncommitted` |

  找不到工具是 `tool-missing`，無法啟動是 `launch`，都算不能用。
- **Rationale**: 完成只看檔案的狀態，不採信「完成」的說法（FR-013）。回報檔是模型的最後一步，
  有它就代表模型自己走到終點，沒做完便是做失敗；沒有它且工具異常結束，代表工作被中途打斷。
  違規排第一，壞成果不會因為結束碼而換手（FR-007）。第 3 列排在結束碼之前，完成的工作不會被重做。
  第 8 列處理「做到一半額度用完，但結束碼是 0」的工具（US2-3），前面幾列已排除正常結束，誤判機會很小。
  字樣（不分大小寫）限於 `usage limit`、`rate limit`、`quota exceeded`、`hit your limit`、`out of credits`、`not logged in`、`not signed in`、`please log in`、`please sign in`。
- **Alternatives**: 只看輸出文字：工具改版就失準。只看結束碼：會把做壞的工作交給下一個，或把額度用完當成失敗。

### D6 時限

- **Decision**: 啟動 30 分鐘後專案沒有任何改變就終止；總時限 4 小時。到時終止整個行程樹。只在 30 分鐘時檢查一次改變。
- **Rationale**: 等待登入的工具可能不會自己結束，沒有上限時流程會停住（SC-003）。正常的 implement 一開始就會勾選任務或寫檔。
  只檢查一次可避免與模型的 git 操作搶 index 鎖；檢查時也設 `GIT_OPTIONAL_LOCKS=0`。
- **代價**: 超過 4 小時的 spec 會停止，下一次由 Claude 接手。Claude 的子 session 不受影響，維持沒有時限。

### D7 排除在每次啟動前重新檢查

- **Decision**: `status` 與 `run` 讀設定檔；driver 在啟動每個其他模型之前再讀一次，並呼叫 009 的 `find_exclusion`。

  | 情況 | 行為 |
  |---|---|
  | 沒有設定檔、清單是空的、專案被排除 | 只用 Claude |
  | 無法辨識專案（`ProjectUnknown`） | 只用 Claude，並回報原因 |
  | `invalid`、`conflict`、無法讀取 | 停止，`models-invalid`，不開任何子 session |
  | 有設定檔但缺少 `sdd_models.py` | 停止，`models-dependency` |

- **Rationale**: 外傳無法復原，換手可能發生在數小時後，期間維護者可能執行過 `/sdd-models exclude`（SC-002）。
  無法辨識時不能當成沒有排除（009 D15）；只用 Claude 已經安全，不需要停止。沒有設定檔時連 `sdd_models.py` 都不需要（FR-010）。
- **補充**: 已有 driver 在執行、需要 `finalize` 或全部完成時，`status` 只顯示設定檔的狀態而不失敗，否則無法接手等待中的流程。

### D8 做失敗後由 Claude 接手

- **Decision**: 該 spec 的 `failures` 不是空的（任何階段，含測試與對照檢查）就不允許 `--external`。
  另外，若最後一筆有判定結果（`succeeded`、`failed`、`verify-failed`）的 implement 出自其他模型，且它失敗，或它之後的最後一次測試不通過，
  則下一步是 `implement`，即使任務已全部勾選。工作說明附上「修復」段落：說明先前的結果、要求檢查已勾選的任務是否真的做完，並使測試通過。
- **Rationale**: FR-003、FR-008。沒有第二條規則時，測試不通過後再次啟動只會重跑測試（E2），Claude 永遠不會接手。
  Claude 做過之後，最後一筆有結果的 implement 就是 Claude 的，規則自動失效，回到 008 的行為。
- **代價**: 維護者自己修好後，仍會開一次 Claude implement 確認。`clear` 會清掉失敗次數，之後又可以使用其他模型。

### D9 留下的未提交變更

- **Decision**: 下列情況的變更視為流程自己留下的（指紋必須與該嘗試結束時相同），可以直接接手：
  同一個 driver 內的換手；其他模型不能用或被中斷之後；其他模型以 `child-failed`、`tasks-unfinished`、`uncommitted`、`worker-timeout` 失敗之後。
  `protected-changed` 等違規仍依 008 停止，由維護者先處理。
- **Rationale**: US2-3 要從做到一半的地方繼續；US3-2 再輸入一次就由 Claude 接手。違規的變更若直接接手，Claude 可能把被改過的 spec 一起 commit。
  不 stash 也不捨棄（008 FR-015）。

### D10 紀錄改為 schema 2

- **Decision**: 嘗試新增 `tool` 與 `handover`，`launch` 新增 `fallback_model`，新增 outcome `unavailable`。讀到 schema 1 時在記憶體中補上預設值，下次寫入時存成 schema 2。
- **Rationale**: 既有專案的失敗次數與基準不能遺失，也不能要求維護者 `clear`。`unavailable` 與 `interrupted` 分開，
  因為後者會接續同一個 session，而本功能不接續其他模型的 session。
- **代價**: 舊版的 sdd-drive 讀不了 schema 2，不支援降版。

### D11 以設定阻擋 push，再以結果檢查

- **Decision**: 啟動其他模型時以 `GIT_CONFIG_COUNT` 環境變數，把每個 remote 的 URL 以 `pushInsteadOf`（明確設定的 `pushurl` 以 `insteadOf`）改寫成不存在的位址；
  已有 `GIT_CONFIG_COUNT` 時接在後面。`copilot` 另有 `--deny-tool`。結束後照 008 比較 remote-tracking refs。
- **Rationale**: 008 以 `--disallowedTools` 事先阻擋 Claude push，其他模型也要有事先的阻擋（FR-012），`agy` 的說明文字沒有列出這種參數。
  環境變數只影響該行程，不修改專案或使用者的 git 設定，兩個平台相同。
- **限制**: 這不是沙箱。刻意改用其他 URL 或 `gh` 仍可能繞過，工作說明明文禁止。
- **Alternatives**: 以 `core.hooksPath` 加 pre-push hook：會停用專案自己的 hook。

### D12 受保護的範圍較大

- **Decision**: 對其他模型，除了 008 的清單，另檢查 `.specify/` 下的所有檔案（`feature.json` 與 `.specify/sdd-drive/` 除外）、其他 spec 資料夾的所有檔案，
  以及 `.specify/sdd-drive/` 的 `state.json` 與 `.gitignore`。HEAD 必須等於開始時的 HEAD 或是它的後代，且分支不變。
  `state.json` 被改時以記憶體中的內容還原，並判為 `protected-changed`。其他檔案不還原。
- **Rationale**: 這些是 008 工作說明已禁止、但沒有檢查的項目，其他模型較可能不遵守。`state.json` 決定失敗次數與判定，不能由模型修改；它是本 skill 自己的檔案，還原不違反原則 III。
  Claude 的檢查不變（FR-010）。

### D13 測試用的替換點

- **Decision**: 新增環境變數 `SDD_DRIVE_TOOLS`（JSON 物件，工具名稱對應指令陣列），存在時取代 `find_tools`；`SDD_DRIVE_TEST_TIMING` 可多兩個選用的鍵 `idle_seconds`、`worker_seconds`。
- **Rationale**: driver 是分離的行程，無法用函式參數替換，與 `SDD_DRIVE_CLAUDE` 相同。測試一律設定它，開發機上真正的 `agy`、`copilot` 就不會被啟動。
