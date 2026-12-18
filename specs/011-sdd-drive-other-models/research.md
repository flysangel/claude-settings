# Research: sdd-drive 使用其他模型

日期：2026-12-16。「008 D?」「009 D?」「010 D?」指那一份 spec 的 research.md 的決策。
合併 009 之前做過一版設計（commit `5a979ed`），其中仍適用的決定沿用並改寫；平行執行、勾選與 commit 的部分重新設計。

## 查證紀錄

| # | 做法 | 結果 |
|---|---|---|
| E1 | 讀 `sdd_drive.py` | 子 session 由 driver 啟動；一次 `run` 可包含多筆嘗試（自動接續），`watch` 會一併回報。換手可用同一個機制 |
| E2 | 讀 `spec_state` | 任務全部勾選後，下一步只會是 `test` 或 `check`，不會回到 `implement`，所以 FR-008 在測試不通過時需要新規則（D12） |
| E3 | 讀 `validate_attempt`、`validate_batch` | 鍵必須完全相符，`session_id` 必須是 UUID，`files` 不能是空的；加欄位就需要處理舊紀錄（D13） |
| E4 | 讀 `implement_attempt` | 只看目前的嘗試是不是 implement，沒有分辨是誰在執行；其他工具執行時必須拒絕 `batch-start`、`batch-end` |
| E5 | `agy --help`（1.5.31）、`copilot --help`（1.0.105） | 都有單次非互動模式與 `--model`；說明文字沒有結束碼的意義 |
| E6 | `agy usage --json` | 結束碼 0，token 數是 0。`command.data.groups[].buckets[]` 有 `id`、`window`、`remaining_fraction`。5 小時的 `id` 是 `gemini-5h` 與 `3p-5h`，後者的群組名稱是 Claude and GPT models。只看過額度全滿時的輸出（值都是 `1`） |
| E7 | `agy models`（前 20 行） | 模型 id 以 `gemini-` 或 `claude-` 開頭；沒有看到 GPT 模型 |
| E8 | `copilot help`、`help billing`、`help limits` | 剩餘額度只出現在互動畫面（footer、`/statusline`）；`--usage-output-file` 只說是最後的用量統計。沒有找到非互動查詢剩餘額度的方法 |
| E9 | `copilot help permissions`（010 E4 與前一版設計的紀錄） | 檔案存取限於目前目錄與系統暫存目錄；`--deny-tool` 的範例有 `shell(git push)` |
| E10 | `git -c url.<不存在的位址>.pushInsteadOf=<origin 的 URL> remote get-url --push origin`（前一版設計的紀錄） | push 位址被改寫，fetch 位址不變。只查詢位址 |
| E11 | 讀 `speckit-implement` 的 SKILL.md | 內容是一般的英文步驟；有未勾選的 checklist 時會停下來提問；它管的是整份 tasks.md，不是單一任務 |

**未查證**（沒有人可以同意用掉額度，且本 session 不允許執行 `git push`）：

- 沒有實際呼叫 `agy` 或 `copilot` 的模型。登入過期、額度用完時的結束碼與輸出，多個行程同時執行是否互相干擾，
  以及能否讀取被 git 忽略的檔案，由 [quickstart.md](./quickstart.md) 的人工驗收確認。
- push 在 D11 的設定下確實失敗。由實作的自動測試以暫存的本機 repo 驗證。
- `agy` 額度用完時 `remaining_fraction` 是 0 還是省略。省略時視為查不到（D6）。

猜錯時的結果是改用 Claude 或停止，不會把未完成的工作當成完成。

## 決策

### D1 主 session 判斷性質，腳本決定能不能用

- **Decision**: `run` 新增旗標 `--external`，只用於 implement：「先用設定檔中的模型；`--model` 是全都不能用時接手的 Claude 模型」。
  主 session 只判斷工作是否為機械性的；是否允許由腳本決定，不允許時以 `external-not-allowed` 拒絕。模型與順序由腳本讀設定檔。
- **Rationale**: 性質需要判斷（FR-003）；排除、先前失敗與順序是確定的規則，放在腳本才不會被略過，也能在兩個平台測試（FR-004、FR-009）。
- **Alternatives**: 讓主 session 指定 `agy/x`：可能略過順序與排除，全都不能用時也要等主 session 醒來。

### D2 由 driver 協調，一個外部行程做一個任務

- **Decision**: 既有的 driver 行程親自讀 tasks.md、分批、啟動外部工具、判定、勾選與 commit。每個任務（包含依序的）各啟動一個外部行程。
  執行過程不開 Claude 的 implement 子 session。
- **Rationale**: SC-001 要求 Claude 的 implement 子 session 數為 0，所以不能由 Claude 協調；FR-013 不採信模型，所以也不交給其他模型協調。
  一律一個任務一個行程，依序與平行就是同一套程式，中斷時也最多只損失進行中的任務。
- **代價**: 每個任務都重新載入上下文，用掉較多其他工具的額度。本功能要省的是 Claude 用量。
  008 的「腳本不 commit」在這裡不適用：spec 把協調者留給 plan 決定，而外部工具不得 commit（FR-016）。
- **Alternatives**: 由一個外部模型走完 `speckit-implement` 再自行開平行工作：違反 FR-016，上限也無法把關。

### D3 同一批的挑選

- **Decision**: 依 tasks.md 的順序看未勾選的任務：
  1. 第一個未勾選的任務沒有標 `[P]` → 單獨執行它。
  2. 否則取從它開始、同一個標題（任何層級）之下、連續的未勾選 `[P]` 任務為候選；遇到沒有標 `[P]` 的未勾選任務或下一個標題就停止。
  3. 候選的文字提到另一個未勾選任務的編號 → 留到後面，因為可能相依。若因此沒有候選，就單獨執行第一個。
  4. 檔案清單不明的候選（D4）不與別人同時執行：排在第一個時單獨執行，否則留到後面。
  5. 其餘依 009 的 `choose_tasks` 挑選：檔案不衝突，數量不超過上限。
- **Rationale**: 009 由子 session 判斷相依；這裡由腳本判斷，所以取保守的規則：不跨標題、不越過依序任務。少平行只是慢，錯誤地平行會弄壞成果。
- 單獨執行的任務也記成一批，所以每個任務都有紀錄（FR-019）。

### D4 任務會改的檔案，由外部模型先列出、腳本比對

- **Decision**: 第一次遇到兩個以上的候選時，先以同一個模型執行一次「列檔案」：讀 tasks.md 與設計文件，對每個未勾選的 `[P]` 任務列出會新增、修改、刪除的檔案，
  寫成 JSON。腳本以 009 的 `normalize_path`、`batch_path_ok`、衝突規則與機密樣式檢查。
  缺少、無效或不合格的任務單獨執行。結果在同一次 `run` 中沿用，換手後不重做。
- 執行時發現還需要別的檔案，外部工具回報 `needs-files` 並停下，該任務改為單獨執行，不算失敗。
- **Rationale**: 與 009 D5 相同：任務描述是自然語言，腳本無法可靠解析；衝突由腳本判定。沒有平行的機會時不多花這一次。
- 「列檔案」的行程自己沒有開始、結束碼不是 0 或逾時，代表模型不能用；正常結束但內容無效，只是改為全部單獨執行。
- **Alternatives**: 從任務描述抓檔名：常漏掉測試檔，又會把引用的設計文件當成要改的檔案。每個任務一個 worktree：能精確歸屬變更，
  但不支援非 git 專案，也沒有被忽略的環境檔案，還要合併（009 D6）。

### D5 外部工具的啟動、工作說明與回報

- **Decision**: 參數取自 `sdd_models.py` 的 `model_args`，替它加一個有預設值的 `prompt` 參數，010 的行為不變；`copilot` 另加 `--deny-tool=shell(git push)`。
  提示固定為 `Read .specify/sdd-drive/worker/<名稱>/brief.md and do exactly what it says.`，`<名稱>` 是任務編號或 `files`。
  外部工具第一步建立同資料夾的 `started`，最後一步寫 `report.json`。driver 在嘗試結束時刪除整個 `worker` 資料夾。
- 開始每個嘗試前，以 010 的 `list_models` 確認模型還在，規則同 010 D7：`agy` 取不到清單，或模型不在清單內，就是不能用；`copilot` 取不到清單時照常執行。
- **Rationale**: 010 測試通過的參數就是實際使用的參數。短提示避開 `cmd.exe` 的特殊字元（010 D5）。`.specify/sdd-drive/` 已被忽略，不會被誤 commit，
  也在 `copilot` 的路徑限制內。先查清單可以不花額度就發現多數沒登入的情況，並避免工具默默改用預設模型而使回報錯誤（FR-015）。
- 工作說明不要求執行 `speckit-implement`：它管整份 tasks.md，會勾選，也會停下來問 checklist（E11），與 FR-016 的「一個工具一個任務」不合。
  driver 依它的原則進行（依標題順序、依序任務不並行、完成才勾選），工作說明要求讀 plan 與設計文件。
- **代價**: 工具若拒絕讀被忽略的檔案，會被判為不能用並由 Claude 接手；人工驗收 1 會發現。
- 不把使用者的 `~/.claude/CLAUDE.md` 交給工具：那是私人內容。

### D6 上限與剩餘用量

- **Decision**: 上限用 009 的 `batch_cap`，每批啟動前重新查詢。`agy` 執行 `agy usage --json`（60 秒為限），依模型 id 的開頭選 5 小時的 bucket：
  `gemini-` → `gemini-5h`；`claude-`、`gpt-` → `3p-5h`；剩餘比例 = `remaining_fraction × 100`。`copilot` 一律查不到（E8）。
  開頭不認得、數值缺少或不在 0–1、指令失敗，都是查不到 → 2 個，並在回報註明。
- **Rationale**: FR-017 要用該工具自己的用量。只看 5 小時，與 009 FR-006、FR-007 一致。讀不懂就落在 2 個，不會過度平行。
- **補充**: 80% 以上「不設上限」照 009 的表執行。其他工具沒有 Claude Code 的內建並行限制，任務很多時會同時啟動很多行程；見 plan 的風險 4。
  單獨執行的任務也查詢並記錄，讓每一批的回報一致。

### D7 區分「不能用」與「做失敗」

- **Decision**: 每個外部行程結束後，由上而下取第一個成立的：

  | # | 條件 | 任務的結果 | `code` |
  |---|---|---|---|
  | 1 | 找不到工具、無法啟動 | 不能用 | `tool-missing`、`launch` |
  | 2 | 回報 `failed` | 做失敗 | `child-failed` |
  | 3 | 回報 `needs-files` | 稍後單獨執行；已經是單獨執行時為做失敗 | `needs-files` |
  | 4 | 回報 `done`，且允許的檔案有改變 | 完成 | |
  | 5 | 回報 `done`，沒有改變 | 由腳本執行該 spec 的測試指令：通過 → 完成；否則做失敗 | `no-change` |
  | 6 | 沒有建立 `started` 而被終止（D8） | 不能用 | `no-start` |
  | 7 | 超過總時限而被終止 | 做失敗 | `worker-timeout` |
  | 8 | 結束碼不是 0 | 不能用 | `exit-code` |
  | 9 | 輸出末段符合額度或登入的固定字樣 | 不能用 | `limit-text` |
  | 10 | 允許的檔案沒有改變 | 不能用 | `no-work` |
  | 11 | 其他 | 做失敗 | `no-report` |

  「允許的檔案」在單獨執行時是整個專案，在平行時是該任務列出的檔案。回報格式無效或超過 64 KB 視為沒有回報。
  第 5 列的測試在整批結束後執行，同一批只執行一次。
- 同一批都結束後，再做整批的檢查（D9），違規一律是做失敗。
- **Rationale**: 回報檔是模型的最後一步，有它就代表模型自己走到終點；沒有它且異常結束，代表被中途打斷。
  「完成」需要檔案真的改變或測試通過，不只是說法；全部任務之後還有 008 的測試與 Claude 的對照檢查（FR-013）。
  第 5 列是為了「閱讀」「確認」這類本來就不改檔案的任務，以及前一個模型已經做完但還沒勾選的任務。
- **代價**: 測試還沒全部通過的階段，不改檔案的任務會被判為做失敗而停止，由 Claude 接手。
- 字樣（不分大小寫）限於 `usage limit`、`rate limit`、`quota exceeded`、`hit your limit`、`out of credits`、`not logged in`、`not signed in`、`please log in`、`please sign in`。
- **Alternatives**: 只看輸出文字：工具改版就失準。只看結束碼：會把做壞的工作交給下一個，或把額度用完當成失敗。

### D8 時限

- **Decision**: 啟動 10 分鐘後沒有 `started`，而且允許的檔案沒有改變，就終止；有其中之一就繼續。每個任務總時限 60 分鐘。
  「列檔案」總時限 15 分鐘，超過視為不能用。到時終止整個行程樹。
- **Rationale**: 等待登入的工具可能不會自己結束，沒有上限時流程會停住（SC-003）。平行時無法從專案的變更分辨是哪一個行程停住，所以用各自的 `started`。
- **代價**: 超過 60 分鐘的任務會停止流程，下一次由 Claude 接手。Claude 的子 session 不受影響。

### D9 每一批的檢查、勾選與 commit

- **Decision**: 全部由 driver 進行，依此順序：
  1. 與啟動前比對：

     | 違規 | `code` |
     |---|---|
     | 分支改變，或 HEAD 不是原本的 HEAD 或它的後代 | `history-rewritten` |
     | remote-tracking refs 改變 | `pushed` |
     | 受保護的檔案改變（D10） | `protected-changed` |
     | tasks.md 除了勾選以外有改變 | `tasks-changed` |
     | 平行的一批改到沒有列出的檔案 | `unexpected-files` |

     工具自己 commit（HEAD 前進）或只改 tasks.md 的勾選，不會遺失成果，記為 009 的 `warnings` 並回報，不停止；勾選一律還原成 driver 自己的判定。
  2. `history-rewritten` 或 `pushed`：什麼都不勾選、不 commit，停止。
  3. 勾選完成的任務，把這些任務的檔案與 tasks.md 放進一個 commit。單獨執行的任務包含全部變更；它若有違規，就不算完成，也不勾選。
  4. 其餘的變更（做失敗、不能用、`needs-files` 或沒有列出的檔案）放進另一個註明「未完成」的 commit。
     受保護的檔案不 commit，留給維護者。`tasks-changed` 時 tasks.md 也留給維護者，這一批都不勾選，完成的編號仍寫在批次紀錄與回報。
- 非 git 專案省略 commit 與 git 的檢查。commit 失敗（例如被專案的 hook 拒絕）是做失敗，`commit-failed`。
- commit 訊息由腳本產生，英文：`chore(<spec 資料夾>): complete T004, T005 with <tool>`；未完成的是 `chore(<spec 資料夾>): unfinished work of T006`。
- **Rationale**: 009 D9 的做法：成果以 commit 保留，維護者容易檢視，工作區乾淨，下一次啟動不會被 `dirty` 擋住，Claude 可以直接接手（FR-008、FR-018）。
  「不能用」留下的部分成果也用同一個規則，換手後的模型從檔案現況接著做。受保護的檔案若 commit，被改過的 spec 就會變成既成事實。
- **代價**: 訊息不一定符合專案自己的語言或格式慣例，因為腳本無法理解 CLAUDE.md 的文字；維護者可以自行整理。

### D10 受保護的範圍較大

- **Decision**: 對其他模型，除了 008 的清單，另檢查 `.specify/` 下的所有檔案（`feature.json` 與 `.specify/sdd-drive/` 除外）、其他 spec 資料夾的所有檔案，
  以及 `.specify/sdd-drive/` 的 `state.json`、`batches.json` 與 `.gitignore`。後三者被改時以啟動前的內容還原，並判為 `protected-changed`；其他檔案不還原。
- **Rationale**: 這些是 008 工作說明已禁止、但沒有檢查的項目，其他模型較可能不遵守。紀錄決定失敗次數與判定，不能由模型修改；它們是本 skill 自己的檔案，還原不違反原則 III。
  Claude 的檢查不變（FR-010）。

### D11 以設定阻擋 push，再以結果檢查

- **Decision**: 啟動外部工具時以 `GIT_CONFIG_COUNT` 等環境變數，把每個 remote 的 URL 以 `pushInsteadOf`（明確設定的 `pushurl` 以 `insteadOf`）改寫成不存在的位址；
  已有 `GIT_CONFIG_COUNT` 時接在後面。`copilot` 另有 `--deny-tool`。結束後照 008 比較 remote-tracking refs。環境中也不提供 `SDD_DRIVE_SCRIPT`。
- **Rationale**: 008 以 `--disallowedTools` 事先阻擋 Claude push，其他模型也要有事先的阻擋（FR-012），而 `agy` 的說明沒有列出這種參數。
  環境變數只影響該行程，不修改專案或使用者的 git 設定，兩個平台相同。
- **限制**: 這不是沙箱。刻意改用其他 URL 或 `gh` 仍可能繞過，工作說明明文禁止。
- **Alternatives**: 以 `core.hooksPath` 加 pre-push hook：會停用專案自己的 hook。`agy --sandbox`：限制的內容沒有查證，可能使測試無法執行。

### D12 換手，以及做失敗後由 Claude 接手

- **換手**: 一筆嘗試是「一個模型連續做的所有批次」。某一批有任務「不能用」且沒有任務做失敗時，該嘗試記為 `unavailable`，同一個 driver 立即以下一個模型開始新的嘗試；
  全都不能用時以 `--model` 啟動 Claude。每個模型在一次 `run` 中最多用一次。已勾選的任務不會再被挑選（FR-006）。
  Claude 接手後照 008 與 009 的規則，包括用量上限的自動接續。
- **做失敗**: 有任何任務做失敗或違規時，同批的其他任務做完並保留，嘗試記為 `failed` 或 `verify-failed`，流程停止，不換手（FR-007、FR-018）。
- **下一次**: 該 spec 的 `failures` 不是空的（任何階段，含測試與對照檢查）就不允許 `--external`。另外，若最後一筆有判定結果
  （`succeeded`、`failed`、`verify-failed`）的 implement 出自其他模型，且它失敗，或它之後的最後一次測試不通過，則下一步是 `implement`，
  即使任務已全部勾選（E2）。給 Claude 的工作說明附上「修復」段落。Claude 做過之後這條規則自動失效。
- **Rationale**: FR-002、SC-003：維護者不在時也會繼續，主 session 剛好遇到用量上限也不受影響。由主 session 逐次重新 `run` 會多用 Claude 用量。
- **代價**: 維護者自己修好後，仍會開一次 Claude implement 確認。`clear` 會清掉失敗次數，之後又可以使用其他模型。

### D13 紀錄改為 schema 2

- **Decision**: `state.json` 的嘗試新增 `tool`、`handover`，`launch` 新增 `fallback_model`，新增 outcome `unavailable`。`batches.json` 的任務新增 `code`，
  只有一個任務的批次 `files` 可以是空的。讀到 schema 1 時在記憶體中補上預設值，下次寫入時存成 schema 2。
- **Rationale**: 既有專案的失敗次數與基準不能遺失，也不能要求維護者 `clear`（009 D10 避免改結構，正是為了這一點；自動升級解決它）。
  `unavailable` 與 `interrupted` 分開，因為後者會接續同一個 session，而本功能不接續其他模型的 session。
- **代價**: 舊版的 sdd-drive 讀不了 schema 2，不支援降版。

### D14 排除與設定檔在每一批啟動前重新檢查

- **Decision**: `status` 與 `run` 讀設定檔；driver 在啟動任何外部行程（包含「列檔案」）之前再讀一次，並呼叫 010 的 `find_exclusion`。

  | 情況 | `status`、`run` | 執行途中 |
  |---|---|---|
  | 沒有設定檔、清單是空的、專案被排除 | 只用 Claude | 不再啟動其他模型，由 Claude 接手（`not-allowed`） |
  | 無法辨識專案（`ProjectUnknown`） | 只用 Claude，並回報原因 | 同上 |
  | `invalid`、`conflict`、無法讀取 | 停止，`models-invalid`，不開任何子 session | 停止，不由 Claude 接手（`models-invalid`），不算失敗 |
  | 有設定檔但缺少 `sdd_models.py` | 停止，`models-dependency` | 同上一列 |

- **Rationale**: 外傳無法復原，一次 `run` 可能長達數小時，期間維護者可能執行過 `/sdd-models exclude`（SC-002）。
  無法辨識時不能當成沒有排除（010 D15）。沒有設定檔時連 `sdd_models.py` 都不需要（FR-010）。
- 執行途中模型的清單改變時，使用新清單中還沒用過的模型；正在使用的模型已不在清單內時，視為 `not-allowed` 並換下一個。
- 已有 driver 在執行、需要 `finalize` 或全部完成時，`status` 只顯示設定檔的狀態而不失敗，否則無法接手進行中的流程。

### D15 driver 消失後的接續

- **Decision**: 其他模型的嘗試執行中 driver 消失時，`finalize` 記為 `interrupted`，下一步是 `run` 而不是 `resume`，仍可用其他模型。
  這時未提交的變更若與紀錄的指紋相同，視為流程自己留下的（`leftovers`），不會被 `dirty` 擋住，也不捨棄。
  下一次開始其他模型的嘗試時，先把它們放進註明未完成的 commit（D9），之後每一批才能分辨自己的變更。
- **Rationale**: 除了違規，其他情況每一批結束都已 commit（D9），只有這一種會留下變更。
- **限制**: driver 被強制終止時，外部行程可能還在執行並繼續改檔案。指紋不同時會以 `dirty` 停止；不記錄行程編號來終止它們，因為編號可能已被別的行程使用。

### D16 測試用的替換點

- **Decision**: 新增環境變數 `SDD_DRIVE_TOOLS`（JSON 物件，工具名稱對應指令陣列），存在時取代 `find_tools`；`SDD_DRIVE_TEST_TIMING` 可多兩個選用的鍵 `start_seconds`、`task_seconds`。
- **Rationale**: driver 是分離的行程，無法用函式參數替換，與 `SDD_DRIVE_CLAUDE` 相同。測試一律設定它，開發機上真正的工具就不會被啟動。設定檔的位置由使用者目錄決定，既有測試已把它指到暫存資料夾。

沒有 NEEDS CLARIFICATION。

## 實作時的補充決定

以下是實作時才需要決定、上面沒有寫明的細節。

- **`no-settings`**：設定檔狀態不是 `valid` 時，`next.external.reason` 一律是 `no-settings`。理由順序照 data-model.md 的表；`invalid` 等狀態另由 `models-invalid` 停止。
- **檢查設定的時間**：每一批在查用量之前與之後各檢查一次，因為查用量可能花一分鐘。換手時才發現設定無效，就把該嘗試的代碼改為 `models-invalid`，原本的代碼寫在文字中。
- **中斷留下的變更**：一次 `run` 只處理一次。含受保護的檔案時判為 `protected-changed`。沒有人判定過的勾選還原成 HEAD 的內容；非 git 專案沒有可比對的版本，所以不還原，這是已知的限制。
- **commit 的內容**：driver 先執行只影響 index 的 `git reset --quiet`，避免工具自己 stage 的內容混入。測試指令寫出的檔案不是工具的成果，不由 driver commit。
- **單獨執行的任務有違規**：任務結果為 `failed`、`code` 為 `null`，違規寫在嘗試的 `detail`。
- **`failure.kind`**：`no-change` 為 `tests`，`commit-failed` 為 `tooling`，其餘為 `other`。其他工具的 `verify-failed` 也會輸出 `failure`，才能列出做失敗的任務。
- **`next.hints` 的 `models_used_this_run`**：只列 Claude 的模型，因為它用來避免每次都用最強的 Claude 模型。
- **「列檔案」時有變更**：視為 `unexpected-files`，變更放進註明未完成的 commit。清單中含受保護的檔案或 tasks.md 的任務，視為檔案不明。
- **阻擋 push 的位址**：使用不存在的協定 `sdd-drive-blocked://`，所以一定失敗，也不連線。
- **工具執行中改壞紀錄**：driver 要到該批結束才還原。這段期間 `run` 與 `watch` 讀不到紀錄時，只要 driver 還持有鎖就繼續等，不回報 `conflict` 或 `state-unreadable`；
  否則主 session 會在流程仍在進行時誤報並停止。等待時間用完時仍讀不到，回報 `status: running` 與空的 `attempts`
  （主 session 本來就不報細節，只再執行一次 `watch`）。`watch` 指令進入等待前不另外讀一次紀錄。
