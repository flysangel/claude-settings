---

description: "011 sdd-drive 可把 implement 交給 Claude 以外的模型 的任務清單"
---

# Tasks: sdd-drive 可把 implement 交給 Claude 以外的模型

**Input**: `/specs/011-sdd-drive-other-models/` 的 plan.md、spec.md、research.md（D1–D16）、data-model.md、contracts/cli.md、contracts/skill.md、quickstart.md

**Tests**: plan.md 與 FR-020 要求兩個平台 CI 上通過的自動測試，因此包含測試任務。

**Organization**: 依 user story 分組。腳本集中在單一檔案 `home/skills/sdd-drive/scripts/sdd_drive.py`，改這支檔案的任務彼此不能標 [P]，需依序執行；只有改不同檔案的任務才標 [P]。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 可同時執行（不同檔案、互不相依）
- 路徑皆為專案根目錄的相對路徑；`SD` = `home/skills/sdd-drive/scripts/sdd_drive.py`

## Phase 1: Setup

- [X] T001 [P] 在 `home/skills/sdd-models/scripts/sdd_models.py` 的 `model_args` 新增有預設值的 `prompt=PROMPT` 參數（contracts/cli.md「sdd_models.py」），010 的指令介面與預設行為不變
- [X] T002 [P] 新增假的 `agy` 與 `copilot` 於 `tests/unit/fixtures/sdd_drive/fake_worker.py`：可由環境變數控制 started／report.json／退出碼／限額文字／停住／改檔案／自己 commit 或勾選，並支援 `agy usage --json` 與 `agy` 的模型清單輸出（供 D5、D6、D7、D16）

---

## Phase 2: Foundational（阻擋所有 user story）

**⚠️ CRITICAL**: 以下皆改 `SD`，須依序進行。

- [X] T003 在 `SD` 實作紀錄 schema 2 與讀取 schema 1 自動升級（data-model.md「state.json」「batches.json」、D13）：`tool`、`handover`、`launch.fallback_model`、`outcome: unavailable`、新的 `detail.code`、批次任務的 `code`；唯讀指令不寫回
- [X] T004 在 `SD` 實作設定檔載入與排除檢查（D14）：沒有設定檔時不載入 `sdd_models.py`；`load_config`／`find_exclusion` 結果對應 `config`、`models`、`excluded`、`excluded_by`；新增 `models-invalid`、`models-dependency` 兩個 `reason` 與結束碼 3；`status` 輸出 `external`、`next.external`、`next.repair`；加入 `SDD_DRIVE_TOOLS` 與 `SDD_DRIVE_TEST_TIMING` 的 `start_seconds`、`task_seconds`（D16）
- [X] T005 在 `SD` 新增 `worker/` 資料夾（加入本 skill 的清單、殘留時啟動前刪除、`clear` 也刪除）、`run --external` 旗標與其 `usage`／`external-not-allowed` 檢查，以及 `batch-start`／`batch-end` 在非 Claude 嘗試時回 `not-implementing`（contracts/cli.md）

**Checkpoint**: schema、設定檔讀取與旗標就緒。

---

## Phase 3: User Story 1 - 把機械性的 implement 交給其他模型 (P1) 🎯 MVP

**Goal**: implement 由設定檔中優先順序最高的可用模型完成，其他階段仍由 Claude，結果由腳本判定。

**Independent Test**: 設定一個假的其他模型，對只有機械性工作的小 spec 執行，implement 由它完成、Claude implement 為 0 次，回報列出工具、模型與理由。

- [X] T006 [US1] 在 `SD` 實作外部工具啟動與工作說明（D5）：用 `model_args(..., prompt=...)`、寫入 `worker/<名稱>/brief.md`、環境依 D11、stdin 空裝置、輸出寫暫存檔、`copilot` 加 `--deny-tool=shell(git push)`
- [X] T007 [US1] 在 `SD` 實作逐任務判定（D7）、受保護範圍擴大與整批檢查（D10）、勾選與 commit 由 driver 進行（D9，只改該行 `[ ]`→`[X]`），並寫入 `attempts[]` 的 `tool`、`model`、`report` 與批次紀錄
- [X] T008 [US1] 在 `SD` 實作 driver 迴圈（data-model.md「一筆其他模型的嘗試」）：無未勾選任務時走 008 的 `verify_phase`；單一任務依序執行；時限（D8：10 分鐘未開始、60 分鐘上限，以 `kill_tree` 終止）
- [X] T009 [P] [US1] 更新 `home/skills/sdd-drive/SKILL.md`（英文）：通則規則 3、8、9、Stage 1 的宣布 `external`、Stage 5 報告、機械性判斷與 `--external` 用法（contracts/skill.md「SKILL.md」）
- [X] T010 [P] [US1] 新增 `tests/unit/test_sdd_drive_external.py` 的基礎測試：成功路徑（Claude implement 為 0 次、其他階段使用 `--external` 為 `usage`）、謊稱完成、沒有改變、自己勾選、回報的 `tool`／`model`／理由；依賴 T002
- [X] T011 [P] [US1] 更新 `tests/unit/test_sdd_drive.py` 與 `tests/unit/test_sdd_drive_batches.py` 的 schema 2 與新增輸出欄位（`tool`、`handover`、`code`、`external`）

**Checkpoint**: 單一模型、依序任務可完成 implement。

---

## Phase 4: User Story 2 - 模型不能用時自動換下一個 (P1)

**Goal**: 不能用時換下一個，全都不能用時由 Claude 從未完成的任務繼續，不算失敗。

**Independent Test**: 兩個模型第一個不能用 → 第二個接手；兩個都不能用 → Claude 接手，失敗次數不變、已勾選任務不重做。

- [X] T012 [US2] 在 `SD` 實作換手（D12、data-model.md「換手」）：`unavailable` 判定（`tool-missing`、`list-failed`、`unknown-model`、`no-start`、`exit-code`、`limit-text`、`no-work`、`not-allowed`）、同一 driver 內換下一個模型、最後以 `launch.fallback_model` 的 Claude 接手、換手理由由腳本產生、`models-invalid` 時停止、`watch` 往回包含 `handover`、driver 消失時 `finalize` 記為 `interrupted` 且下一步為 `run`（D15）
- [X] T013 [US2] 在 `SD` 實作給 Claude 的工作說明附加段（接手／修復，contracts/skill.md），沒有其他模型嘗試時內容與 009 完全相同
- [X] T014 [US2] 在 `tests/unit/test_sdd_drive_external.py` 新增換手測試：D7 每一列、做到一半換手、已勾選任務不重做、失敗次數不變、全都不能用由 Claude 接手、執行途中設定檔變無效、停住的工具被終止
- [X] T015 [US2] 更新 `home/skills/sdd-drive/SKILL.md` 的 Stage 3：`unavailable` 回報、`models-invalid` 與 `models-dependency` 處理、其他工具 `interrupted` 說明

---

## Phase 5: User Story 3 - 模型做失敗時停止，下次由 Claude 接手 (P1)

**Goal**: 做失敗或違規時停止整個流程，下次由 Claude 修復。

**Independent Test**: 讓外部模型留下未完成任務，流程停止、後面的 spec 未開始；再次執行由 Claude 實作。

- [X] T016 [US3] 在 `SD` 實作做失敗停止與違規代碼（`no-change`、`worker-timeout`、`history-rewritten`、`tasks-changed`、`unexpected-files`、`commit-failed`、push 阻擋檢查 D11；未完成工作放獨立 commit、違規變更不還原），以及 spec 狀態的修復規則（`next.repair`、`next_phase: implement`、`state: failed`，data-model.md「spec 的狀態」）
- [X] T017 [US3] 在 `tests/unit/test_sdd_drive_external.py` 新增做失敗測試：每個代碼、後面的 spec 未開始、沒有換手、測試不通過的修復、push 失敗、改 spec、改寫歷史、改紀錄
- [X] T018 [US3] 更新 `home/skills/sdd-drive/SKILL.md` 的 Stage 3、Stage 4：其他工具 `failed`／`verify-failed` 的停止回報與新代碼說明、以 `next.repair` 說明下次由 Claude 修復

---

## Phase 6: User Story 4 - 被排除或沒有設定的專案只用 Claude (P1)

**Goal**: 排除、無設定、設定損壞三種情況的行為正確。

**Independent Test**: 被排除或無設定檔時啟動其他模型次數為 0；設定檔損壞時不開任何子 session。

- [X] T019 [US4] 在 `SD` 完成 `next.external` 的不允許理由順序（`no-settings`、`no-models`、`excluded`、`project-unknown`、`failed-before`），並在每次啟動外部行程（含「列檔案」）前重新檢查，確保兩批之間才被排除也不啟動
- [X] T020 [US4] 在 `tests/unit/test_sdd_drive_external.py` 新增測試：排除、專案無法辨識、兩批之間才排除、無設定檔（缺少 sdd-models 仍可執行，工作說明不變）、`invalid`／`conflict`／無法讀取時 `claude` 啟動 0 次
- [X] T021 [US4] 更新 `home/skills/sdd-drive/SKILL.md` 的 Stage 1 宣布與規則 8 第 1 條（不允許時用 Claude 並寫出 `next.external.reason`）

---

## Phase 7: User Story 5 - 其他模型也平行執行任務 (P2)

**Goal**: `[P]` 任務依 009 規則由其他模型分批同時執行，上限依該工具自己的用量。

**Independent Test**: 兩個改不同檔案的 `[P]` 任務同時執行；改同一檔案的兩個任務不同時。

- [X] T022 [US5] 在 `SD` 實作挑選候選與「列檔案」（D3、D4）：標題界線、依序任務、相依、同檔案、檔案不明、`needs-files`；報告逐一驗證，不合格視為檔案不明
- [X] T023 [US5] 在 `SD` 實作用量查詢與上限（D6）：`agy usage --json`（60 秒、只讀 `id` 與 `remaining_fraction`）、依模型 id 開頭選 bucket、009 的 `batch_cap`、查不到或 `copilot` 時上限 2、每批前重新計算；批次紀錄寫入 `remaining_percent`、上限與各任務 `tool`／`model`／`code`
- [X] T024 [US5] 在 `SD` 實作同批同時啟動與整批檢查（D9）：一個失敗時等其他任務做完並保留完成者、不開始新任務；失敗與不能用同時發生以失敗為準；`head-moved`、`tasks-changed` 警告
- [X] T025 [US5] 在 `tests/unit/test_sdd_drive_external.py` 新增平行測試：界限值、兩個 bucket、每種查不到、`copilot`、兩批之間用量改變、不呼叫 Claude 的探測、以時間重疊確認同時執行、同檔案不同時、一批中一個失敗、一批中模型變不能用
- [X] T026 [US5] 更新 `home/skills/sdd-drive/SKILL.md` 的批次回報（`tool`、`code`、`remaining_percent` 說明、查不到時上限為 2）與 brief 內容規則

**Checkpoint**: 全部 user story 完成。

---

## Phase 8: Polish & Cross-Cutting

- [X] T027 [P] 更新 `tests/unit/test_sdd_drive_skill.py`：SKILL.md 與 README 的關鍵字與順序檢查（FR-021、contracts/skill.md），並確認 skill 資料夾仍恰好三個檔案
- [X] T028 [P] 更新 `home/skills/sdd-drive/README.md`（繁體中文）：新增「使用其他模型」，並修正前置需求、「只需要 Claude Code」「本 skill 不 commit」「模型的選擇」「紀錄」的說法
- [X] T029 [P] 更新 `home/skills/sdd-models/README.md`：移除「還不會使用這份設定」的說法
- [X] T030 [P] 更新根目錄 `README.md` 的 `/sdd-drive` 與 `/sdd-models` 兩節
- [X] T031 [P] 在 `tests/unit/test_sdd_models.py` 確認 `model_args` 預設行為不變（新增 `prompt` 參數的測試）
- [X] T032 執行 `uv run --with pytest pytest`，修正失敗；確認 Windows 的 `.cmd` 相關路徑在測試中被涵蓋，並依 quickstart.md 檢查自動測試不使用網路與額度

---

## Dependencies & Execution Order

- Phase 1 無相依；T001、T002 可同時。
- Phase 2（T003→T004→T005）依序，且阻擋所有 story；T006 使用 T001 的 `prompt` 參數。
- US1（T006→T007→T008）為 MVP；US2–US5 的 `SD` 任務接在其後依序進行（T012→T013→T016→T019→T022→T023→T024）。
- 各 story 的測試與 SKILL.md 任務（標 [P]）在對應的 `SD` 任務完成後即可進行；但 `SKILL.md` 的多個任務（T009、T015、T018、T021、T026）改同一檔案，彼此 MUST 依序，不可同時。
  同理 `tests/unit/test_sdd_drive_external.py` 的 T010、T014、T017、T020、T025 彼此依序。
- Polish 在所有 story 之後；T032 最後。

### Parallel Opportunities

- T001 與 T002。
- 同一階段內，改不同檔案的任務可同時（例如 T008 搭配 T009 與 T010）；同檔案的任務（`SD`、SKILL.md、test_sdd_drive_external.py）不標 [P]，只有每個檔案第一次出現者（T009、T010）標 [P]。
- T027–T031 改不同檔案，可同時。

## Implementation Strategy

1. MVP：Phase 1、2、US1，驗證單一模型依序完成 implement。
2. 依序加入 US2（換手）、US3（失敗停止與修復）、US4（排除與設定檢查）、US5（平行與上限）。
3. 最後 Polish 與完整測試。

## Notes

- 以下需維護者或 push 後才能完成，不列為任務：quickstart.md 的人工驗收 1–7（會用掉外部工具額度，每個工具各做一次第 1 項，並在 Windows 重複第 1、2 項）；push 後確認 `ubuntu-latest` 與 `windows-latest` 的 CI `test` job 通過。
- 人工驗收若出現 `no-start`、`no-work` 或第 3 項被判為做失敗，依 quickstart.md 調整 research.md 的 D5、D7、D8。
- 因 `SD` 與 SKILL.md 為單一檔案，故 [P] 僅用於不同檔案的任務。

## Phase 9: Convergence

- [X] T033 讓 `home/skills/sdd-drive/scripts/sdd_drive.py` 的 `command_watch` 在 driver 仍持有鎖而紀錄暫時讀不到時繼續等待：它在進入 `watch_loop` 前直接呼叫 `read_records`，會立刻回報 `conflict` 或 `state-unreadable`；並在 `tests/unit/test_sdd_drive_external.py` 新增以 `watch` 指令接手時的測試 per plan: research.md 實作時的補充決定「工具執行中改壞紀錄」 (partial)
