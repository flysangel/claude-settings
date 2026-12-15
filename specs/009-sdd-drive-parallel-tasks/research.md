# Research: sdd-drive 在 implement 階段平行執行可平行的任務

**Feature**: `009-sdd-drive-parallel-tasks` | **Date**: 2026-12-15

前半是實測紀錄（E1–E6），後半是決策（D1–D12）與設計取捨（T1–T6）。提到 008 的決策時寫「008 D1」。

## 實測紀錄

環境：Linux，`claude` 2.1.347。一律在 `mktemp -d` 的假專案進行，啟動參數與 008 的 driver 相同
（`claude -p --output-format stream-json --verbose --permission-mode acceptEdits --permission-prompts none --allowedTools Bash Skill …`）。

### E1. 無頭的子 session 可以同時執行多個 subagent，並逐一指定模型

要求子 session（`sonnet`）發出 3 個 Agent 呼叫（`run_in_background: false`，模型為 `haiku`、`haiku`、`sonnet`），各自 `sleep 8`：

- 三者開始的時間相差不到 2 秒、各約 8 秒結束，確實同時執行；三個都結束後子 session 才進行下一步。
- 不需要額外的權限參數，subagent 的 Bash 與 Write 都沒有被拒絕。
- 結果的 `modelUsage` 同時列出 `claude-haiku-5-5` 與 `claude-sonnet-5-5`；`subagent_stats` 有 `spawned`、`completed`、`refused.concurrency_limit` 等計數。

### E2. `rate_limit_event` 在這個 session 中只出現一次

E1 的子 session 與 3 個 subagent 共發出十多次模型請求，整段 stream-json 只有第一次回應後的一則 `rate_limit_event`。
因此「driver 從子 session 的輸出讀到用量，再轉存給子 session」可能只得到 session 開始時的值，不符合 FR-008 的「最新的剩餘用量」。
什麼情況會再送出（例如狀態改變時）沒有查證。

### E3. 另開一個極小的 `claude -p` 可以取得最新用量

```text
echo "Reply OK" | claude -p --model haiku --output-format stream-json --verbose --no-session-persistence \
  --tools "" --setting-sources "" --strict-mcp-config --system-prompt "Reply OK."
```

- 1.6 秒完成，約 600 個輸入 token（`total_cost_usd` 0.00012）。
- 輸出含一則 `rate_limit_event`，`unifiedWindows.five_hour` 為 `{"utilization": 0.2, "resetsAt": …, "status": "allowed"}`。
- 在 Claude Code 的 Bash 工具內執行同樣成功（本實驗就是如此），所以子 session 可以呼叫會做這件事的腳本。

### E4. `/usage` 不耗 token，但只有文字

`echo "/usage" | claude -p …` 在 1 秒內回覆，`total_cost_usd` 為 0、`num_turns` 為 0，內容是
`Current session: 20% used · 1h 2m of 5h · resets …` 這類給人看的文字，沒有結構化欄位。數值與 E3 相同。

### E5. 一般的 subagent 會自己 commit 與切換分支；專用的 agent 定義可以避免

- E1 的兩個 `haiku` subagent（`general-purpose`）在沒有被要求的情況下各自執行 `git checkout -b …` 與 `git commit`。
  原因**推測**是讀到使用者的 CLAUDE.md（完成就 commit、在 main 上先開分支）。這違反 FR-005，切換分支還會影響其他 subagent。
- 改以 `--agents <JSON>` 定義專用的 `sdd-task`（系統提示禁止改 tasks.md 與任何會改變狀態的 git 指令、明說優先於 CLAUDE.md，
  `disallowedTools` 為 `Agent`、`Workflow`、`Skill`），並在假專案的 CLAUDE.md 放入同樣的 commit 規則：3 個任務都沒有 commit、沒有切換分支，
  最後一行依要求回報 `RESULT: done` 或 `RESULT: failed - <reason>`；其中 1 個必定失敗，另外 2 個照常完成。
- 定義中沒有 `model`、呼叫時也不給 `model` 時，subagent 使用子 session 的模型；給 `haiku` 時使用 haiku。
- 只試了一次，不能證明永遠遵守，所以另有事後檢查（D7）。

### E6. 環境變數會傳到子 session 的 Bash；Claude Code 有內建的並行限制

- 啟動 `claude` 時設定的環境變數可以在子 session 的 Bash 工具中讀到，值含空白時加引號即可。
- 執行檔內有環境變數名稱 `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`、`CLAUDE_CODE_MAX_SUBAGENTS_PER_SESSION`、`CLAUDE_CODE_SUBAGENT_MODEL`、
  `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`。預設值與效果沒有查證；超過內建限制時由 `subagent_stats.refused` 計數是依欄位名稱的**推測**。

## 決策

### D1. 由子 session 以 Agent 工具啟動 subagent，以「批次」為單位，整批結束才開始下一批

- **Decision**：implement 子 session 在同一則訊息發出一批 Agent 呼叫，全部 `run_in_background: false`；整批結束後才勾選、commit、開始下一批。
- **Rationale**：E1 證實可行；FR-001、FR-005 本來就把分批與勾選交給子 session。整批等待讓「同時執行的數量」不超過批次大小（SC-002 容易保證），
  也自然滿足 FR-008（不中止執行中的）與 FR-010（讓已在執行的做完、不開始新任務）。
- **Alternatives considered**：
  - driver 直接為每個任務開一個 `claude -p`：每個任務都要重新載入上下文，勾選與 commit 也不再由 implement 子 session 進行，不符合 FR-005。
  - 滾動補位（一個結束就補一個）：需要背景 subagent，無頭模式下的等待與通知行為未驗證，失敗時還要處理已補上的任務；見 T1。

### D2. 用量由腳本以極小的探測取得，不從子 session 的輸出轉存

- **Decision**：每次開始一批前，腳本執行 E3 的探測，讀取最後一則有 `unifiedWindows.five_hour` 的 `rate_limit_event`：
  `status: "rejected"` → 剩餘 0%；否則剩餘 = `100 − utilization × 100`（四捨五入到小數 6 位以消除浮點誤差，限制在 0–100）。
  `utilization` 缺少或不是非負數、60 秒沒有完成、無法啟動、沒有事件 → 「查不到」。探測本身被用量上限拒絕時，只要事件有數值仍採用。
- **Rationale**：E2 顯示轉存的值會過時；E3 是結構化欄位，與 008 D17「只用結構化資訊、不解析文字」一致，成本可忽略。
  同一帳號的其他 session 也會用掉額度，只有當下查詢才反映。任何讀不懂的情況都落在「查不到」，依 FR-009 採 2 個，不會過度平行。
- **Alternatives considered**：轉存事件（E2，過時）；解析 `/usage` 文字（E4，免費，但格式是給人看的，可能隨版本或語言改變）；
  直接呼叫用量 API（要讀取登入憑證，不採用）。

### D3. 上限由腳本計算並把關

- **Decision**：依 FR-006 的表計算 `cap`：≥80 → `null`（不設上限）、≥50 → 5、≥30 → 2、其餘 → 1；查不到 → 2。只看 `five_hour`，不看 `seven_day`（FR-007）。
  子 session 送出候選任務，腳本回傳這一批要啟動哪些，數量不超過 `cap`。
- **Rationale**：界限值由程式決定才能測試，也不依賴模型記得規則。
- 「不設上限」指本功能不設；Claude Code 內建的限制（E6）不覆寫。被內建限制拒絕而沒有啟動的任務記為 `interrupted`，留待下一批。

### D4. 兩個給子 session 使用的指令：`batch-start` 與 `batch-end`

- **Decision**：見 [contracts/cli.md](./contracts/cli.md)。
  - `batch-start` 從 stdin 讀候選任務（編號、模型、會改的檔案），驗證 → 查用量 → 依序挑選不衝突且不超過上限的任務 → 寫入紀錄 → 回傳 `launch` 與 `deferred`。
  - `batch-end` 記錄每個任務的結果，並回傳 `next`：`continue` 或 `stop`。
  - 上一批未結束時拒絕開始（`batch-open`）；同一次嘗試中有任務失敗後拒絕開始（`batch-stopped`），所以失敗後不會再有新的批次（SC-004）。
- **Rationale**：一次呼叫完成查詢、計算與挑選，上限與用量必定是同一次的值；回報所需的資料（FR-014）在產生的當下就寫進檔案，不靠子 session 回憶。
- 候選以 JSON 從 stdin 傳入，避免檔名的引號與空白問題。指令在子 session 的 Bash 工具執行，兩個平台寫法相同。
- **Alternatives considered**：只提供查詢上限的指令、由子 session 自行分批與回報（不可測，SC-002、SC-003、SC-006 只能相信模型）。

### D5. 檔案衝突由子 session 列出檔案、腳本比對

- **Decision**：每個候選 MUST 列出會新增、修改或刪除的檔案（專案相對路徑）。腳本正規化後不分大小寫比較，相同或一個是另一個的上層目錄即為衝突；
  依候選順序挑選，衝突的放進 `deferred`（`file-conflict`）。spec 的 `tasks.md`、`.specify/` 下的路徑、絕對路徑與含 `..` 的路徑一律拒絕。
- **Rationale**：任務描述中的檔案是自然語言，腳本無法可靠解析；子 session 讀過 plan，能列出包括測試檔在內的檔案。
  不分大小寫是因為 Windows 的檔案系統通常如此，且兩個平台的結果要相同（原則 II）。
- `sdd-task` 的系統提示要求只改列出的檔案，需要其他檔案時停下並回報失敗。

### D6. 所有 subagent 共用同一個工作目錄，不使用 worktree

- **Decision**：不為 subagent 建立各自的工作目錄。
- **Rationale**：同一批宣告的檔案不重疊（D5），不需要隔離；worktree 需要合併，而工作說明禁止 merge 與切換分支，
  還會多出失敗時要收拾的目錄（原則 III）。接續時「檢查檔案現況」也只需要看一個地方。
- 代價：subagent 執行測試時可能看到別人做到一半的檔案。因此 subagent 只執行自己檔案的測試，整套測試由子 session 在批次之外執行。

### D7. 專用的 agent 定義 `sdd-task`，以啟動參數傳入

- **Decision**：driver 只在 implement 階段加上 `--agents <JSON>`（內容見 [contracts/skill.md](./contracts/skill.md)）；工作說明要求批次的任務一律使用它。
- **Rationale**：E5 顯示一般的 subagent 會 commit 與切換分支，專用定義能避免；系統提示由腳本固定提供，不靠子 session 轉述。
  以參數傳入就不必在專案或使用者的 `.claude/agents/` 放檔案（原則 III）。禁用 `Agent`、`Workflow` 可避免 subagent 再開 subagent 而超過上限。
- **事後檢查**：`batch-start` 記下 HEAD、分支與 `tasks.md` 的雜湊，`batch-end` 比對；改變時寫入 `warnings`（`head-moved`、`branch-changed`、`tasks-changed`）並回報給維護者。
  只有 `branch-changed` 會要求停止，因為之後的 commit 會落在錯的分支，而子 session 不得切換分支。另外兩種不會遺失成果，只回報。

### D8. 模型

- **Decision**：候選的 `model` 為 `inherit`（與子 session 相同）或比子 session 弱的 `haiku`、`sonnet`、`opus`。強弱順序為 `haiku < sonnet < opus < fable`，
  子 session 的模型取自目前這筆嘗試的 `model`，以名稱中包含的家族判定。同級寫成明確名稱時視為 `inherit`；更強時拒絕（`model-too-strong`）；
  子 session 的家族無法判定時只接受 `inherit`。「機械性或需要設計」由子 session 依工作說明判斷。
- driver 啟動 implement 子 session 時從環境移除 `CLAUDE_CODE_SUBAGENT_MODEL` 與 `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`，
  避免外部設定蓋過逐任務的選擇（效果依名稱推測，E6）。
- **Rationale**：「不得更強」可由程式判定（SC-007），「工作性質」不行。`haiku` 的子 session 沒有更弱的選擇，一律 `inherit`。
- 回報的是指定的模型；既有的 `model_used`（實際用過的所有模型）並列，可供對照。

### D9. 失敗、中斷與接續

- **失敗**：子 session 檢查每個任務的成果後呼叫 `batch-end`；有失敗時依序：勾選完成的任務並 commit（只含這些任務的檔案與 tasks.md）→
  把失敗任務留下的變更放進另一個 commit，訊息寫明是未完成的工作與任務編號 → 以 `failed` 結束，`tasks` 列出失敗的編號。
  - 另外 commit 的理由：失敗後工作區若有未提交的變更，008 的 `dirty` 會擋住再次啟動；捨棄變更則違反 008 的 FR-015。單獨一個 commit 讓維護者容易檢視或還原。
  - 之後由 008 既有的 `failed` 處理停止整個流程，`failures.implement` 加 1。
- **再次啟動**：沿用「只做未勾選的任務」。工作說明另外要求開始未勾選的任務前先檢查檔案現況，因為可能有部分成果。
- **中斷**：整個子 session 被中斷時，008 的 `usage-limit`、`interrupted` 等分類與自動接續不變。接續會產生新的嘗試，
  較早的嘗試留下沒有結束的批次時，把沒有結果的任務記為 `interrupted`。
- **單一 subagent 因 API 錯誤、用量上限或內建限制而沒有做完**：記為 `interrupted`，不是失敗；下一批可再排入。
  同一個任務在同一個 session 第二次如此時，子 session 以 `failed`、`tooling` 回報，避免無限重試。

### D10. 批次紀錄放在新檔案 `.specify/sdd-drive/batches.json`

- **Decision**：不改 `state.json` 的結構，另用一個檔案，以嘗試的編號（`attempt`）對應。driver 在 implement 子 session 開始前與結束後寫入，
  `batch-start`、`batch-end` 在子 session 執行期間寫入，兩者時間上不重疊。
- **Rationale**：`state.json` 的驗證要求鍵完全相符，加欄位會讓既有專案的紀錄變成 `state-unreadable`，需要 `clear` 而失去基準。
  driver 在子 session 執行期間持有鎖，分開檔案也維持「`state.json` 只由持鎖者寫入」。
- `batches.json` 讀不懂時不影響流程的狀態判定：回報中 `batches` 為 `null`，`batch-start` 則以 `batches-unreadable` 拒絕，由維護者決定是否 `clear`。

### D11. 沒有走批次的 `[P]` 任務要看得見

- **Decision**：driver 在子 session 開始前記下未勾選的 `[P]` 任務，結束後把「已勾選但不在任何批次」的列為 `unbatched`，主 session 回報；不算失敗。
- **Rationale**：子 session 是否遵循工作說明無法由腳本強制（008 O2：不採信說法）。任務已做完，為此判失敗沒有好處，但維護者要能發現平行沒有發生。
- 沒有標 `[P]` 的任務由子 session 自己依序做，不進批次（FR-003）；`batch-start` 拒絕它們（`not-parallel`）。只剩一個 `[P]` 任務時也走批次，規則才一致。

### D12. tasks 階段以工作說明引導拆分

- **Decision**：tasks 的工作說明增加：設計允許時把工作拆成改不同檔案、互不相依的任務並標 `[P]`；每個任務寫出會改的檔案；
  會改同一檔案的任務不都標 `[P]`；MUST NOT 修改 plan.md 或為了平行改變設計。仍由 `speckit-tasks` 產生。
- **Rationale**：`speckit-tasks` 本來就有 `[P]` 的定義（不同檔案、不依賴未完成的任務），只需強調；不修改 Spec Kit（原則 I、FR-016）。plan 的工作說明不變。

### D13. 實作時補上的細節

- **探測後重新檢查**：探測可能要數秒，`batch-start` 在寫入前重新讀取紀錄並再檢查一次前提與候選。
  理由：同時呼叫兩次，或子 session 已結束而指令仍在執行時，不會多出一個 open 的批次。
- **探測的輸出寫到暫存檔而不是 pipe**：逾時後若還有孫行程存活（Windows 的 `claude.cmd`），不會讓指令繼續等待。
- **`files` 也拒絕 `specs`、某份 spec 的整個資料夾與專案根目錄（`.`）**：它們是 `tasks.md` 或 `.specify/` 的上層目錄，等於指向這些檔案。
  路徑中間的 `.` 也會去掉，否則 `a/./b` 與 `a/b` 不會被判為衝突。
- **較新的舊紀錄**：開始嘗試時，`batches.json` 中編號不小於這次嘗試的紀錄會移除。它們只可能屬於已不存在的 `state.json`，留著會對應到錯誤的嘗試。
- **`--agents` 的 JSON 以 `<` 這類寫法表示 `<`、`>`、`&`**：`claude` 在 Windows 是 `.cmd` 時，`cmd.exe` 可能解讀這些字元；JSON 的內容不變。
- **中斷任務留下的變更，在停止時與失敗任務的放在同一個未完成的 commit**：否則工作區不乾淨，會被 008 的 `dirty` 擋住再次啟動（理由同 D9）。

## 設計取捨

- **T1. 批次等待最慢的任務**：一批中其他任務做完後，名額會閒置。換得上限、失敗與 commit 的規則簡單且可測。
- **T2. 批次執行中被中斷時，已做完的任務可能還沒勾選**：勾選在整批結束後進行。接續時先檢查檔案現況再接著做；已勾選的不重做。
- **T3. subagent 是否真的依 `launch` 啟動，腳本不驗證**：腳本決定並記錄名單，實際啟動由子 session 執行。quickstart 以真實執行確認。
- **T4. 探測用掉少量額度**：每批約 600 個輸入 token 的 haiku（E3），相較一個任務可忽略。
- **T5. 探測依賴 `rate_limit_event` 的欄位**：與 008 D17 相同的依賴；改變時退化為最多 2 個並註明查不到。
- **T6. 只看 5 小時用量**：維護者已接受（spec 的 Assumptions）。

沒有 NEEDS CLARIFICATION。仍未查證的是 Windows 上的真實執行與內建並行限制的數值：
前者列入 quickstart 的人工驗收，後者依 D3 處理。
