---

description: "sdd-drive 可把 implement 交給 Claude 以外的模型 的任務清單"
---

# Tasks: sdd-drive 可把 implement 交給 Claude 以外的模型

**Input**: `/specs/010-sdd-drive-other-models/` 的 plan.md、spec.md、research.md、data-model.md、contracts/、quickstart.md

**Tests**: spec 的 FR-016 要求兩個平台的 CI 上有自動測試，因此每個故事都有測試任務。測試使用假的 `claude`、`agy`、`copilot`，不用網路與額度。

**Organization**: 依 user story 分組。四個故事都是 P1；US1 為 MVP。腳本全部在單一檔案 `home/skills/sdd-drive/scripts/sdd_drive.py`（plan 的 Structure Decision），因此改它的任務彼此不標 [P]，須依序執行。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 改不同檔案、不依賴未完成的任務，可同時執行
- 引用的 D1–D13、E1–E7 指 [research.md](./research.md)；欄位規則見 [data-model.md](./data-model.md)；介面見 [contracts/](./contracts/)
- 腳本與 SKILL.md、工作說明為英文；README 為繁體中文（constitution VI）

## Phase 1: Setup（共用基礎）

**Purpose**: 兩個互不相關的小改動，其他任務依賴它們

- [ ] T001 [P] 在 `home/skills/sdd-models/scripts/sdd_models.py` 的 `model_args(tool, command, model, folder, prompt=PROMPT)` 新增有預設值的 `prompt` 參數（contracts/cli.md 的 `sdd_models.py` 一節，research D3）；009 的指令介面與預設行為不變
- [ ] T002 [P] 建立假的外部工具 `tests/unit/fixtures/sdd_drive/fake_worker.py`：可由環境變數指定行為（勾選任務並 commit、寫 `worker-report.json`、結束碼、停住不動、輸出額度字樣、改保護檔案、改寫歷史、push），Windows 與 Linux 皆可由 `SDD_DRIVE_TOOLS` 指到（research D13；Windows 含 `.cmd` 包裝）

---

## Phase 2: Foundational（阻擋所有故事）

**Purpose**: schema 2、設定檔讀取與 `status` 的新欄位；所有故事都依賴

**⚠️ CRITICAL**: 完成前不得開始任何 user story

- [ ] T003 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 將 `state.json` 升為 `schema: 2`：`attempts[].tool`、`handover`、`launch.fallback_model`、outcome `unavailable`、新的 `detail.code`（data-model 的「紀錄」一節）；`validate_attempt` 的規則依此調整；`tool` 不是 `claude` 時 `phase` 必為 `implement`、`session_id` 為 `null`、`model_used` 為 `[]`
- [ ] T004 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作讀取 schema 1 的自動升級（記憶體補 `tool: "claude"`、`handover: false`、`fallback_model: null`；唯讀指令不寫回、下次寫入存 schema 2；失敗次數與基準保留）（D10，依賴 T003）
- [ ] T005 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作設定檔讀取：沒有設定檔時不載入 `sdd_models.py`；有設定檔才以 `importlib` 載入相鄰的 `sdd_models.py`（缺少為 `models-dependency`），呼叫 `load_config`、`find_exclusion`，並處理 `ProjectUnknown`（D7，依賴 T001、T003）
- [ ] T006 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作 `status` 的頂層 `external`（`config`、`models`、`excluded`、`excluded_by`）與 `next.external`（`allowed`、`reason`，取值順序：`no-settings`、`no-models`、`excluded`、`project-unknown`、`failed-before`）；`status`、`run`、`test` 遇到 `invalid`、`conflict`、無法讀取時以 `models-invalid`（結束碼 3）停止，`status` 在已有 driver 執行、需要 `finalize` 或全部完成時只顯示狀態不失敗（D7、D8；contracts/cli.md；依賴 T005）
- [ ] T007 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 加入測試用的環境變數 `SDD_DRIVE_TOOLS`（JSON 物件；格式不符為 `usage`；取代 `find_tools`）與 `SDD_DRIVE_TEST_TIMING` 的 `idle_seconds`、`worker_seconds`（D13，依賴 T003）
- [ ] T008 [P] 更新 `tests/unit/test_sdd_drive.py`：schema 與輸出欄位（`tool`、`handover`、`counts_as_failure` 對 `unavailable` 為 `false`、`launch.fallback_model`）；並新增 `tests/unit/test_sdd_drive_external.py` 的 schema 1 升級（失敗次數與基準保留、唯讀指令不寫回）、`status` 的 `external` 與 `next.external` 各種 `reason`、缺少 sdd-models 仍可在沒有設定檔時執行

**Checkpoint**: schema 2 與 `status` 可用，既有 008 測試通過

---

## Phase 3: User Story 1 - 把機械性的 implement 交給其他模型 (Priority: P1) 🎯 MVP

**Goal**: `run --external` 依設定檔順序啟動 `agy` 或 `copilot` 做 implement，由腳本判定結果；其他階段仍由 Claude 執行

**Independent Test**: 設定一個假的其他模型，對只有機械性工作的小 spec 執行 `run --external`，Claude implement 數為 0，回報有工具、模型與理由

### Tests for User Story 1

- [ ] T009 [US1] 在 `tests/unit/test_sdd_drive_external.py` 新增 US1 測試：`--external` 與其他 `--phase`、`--resume`、`--fresh` 並用為 `usage`；`external-not-allowed`（結束碼 1）；成功時 Claude implement 為 0 次；選擇依設定檔順序；找不到的工具；D5 判定表的第 1–9 列各一個案例；完成但回報檔說謊（任務沒勾選）仍判做失敗；push 被阻擋（`pushInsteadOf`）；改 spec、改 `state.json`（被還原並判 `protected-changed`）；每筆嘗試都有 `tool`、`model`、`reason`（依賴 T002、T008）

### Implementation for User Story 1

- [ ] T010 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 為 `run` 新增 `--external` 旗標與檢查：只接受 `--phase implement`；`next.external.allowed` 不是 `true` 時以 `external-not-allowed` 結束（D1；contracts/cli.md）
- [ ] T011 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作其他模型的啟動：以 `sdd_models.model_args(..., prompt=...)` 組參數（`copilot` 加 `--deny-tool=shell(git push)`）、固定提示 `Read .specify/sdd-drive/worker-brief.md and do exactly what it says.`、寫 `worker-brief.md`（英文，內容依 contracts/skill.md「給其他模型的工作說明」；不含絕對路徑與信箱）、刪除舊 `worker-report.json`、stdin 為空裝置、輸出寫到暫存檔、`GIT_CONFIG_COUNT` 阻擋 push（已有時接在後面）（D3、D4、D11）
- [ ] T012 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作時限與行程終止：30 分鐘專案沒有改變就以 `kill_tree` 終止、總時限 4 小時、只檢查一次、`GIT_OPTIONAL_LOCKS=0`（D6，依賴 T011）
- [ ] T013 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作判定：開始前的基準（受保護檔案雜湊、任務編號、HEAD、分支、remote-tracking refs、檔案雜湊）、擴大的保護範圍與 `state.json` 還原、D5 判定表第 1–9 列、`detail.text` 取代機密後最多 500 字元、嘗試結束後刪除兩個工作檔與輸出檔、殘留檔在下次啟動前與 `clear` 時刪除（D5、D12；依賴 T011、T012）
- [ ] T014 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 讓 `run` 與 `watch` 輸出新的 `attempts[]` 欄位，並確認流程開始時 `status` 提供設定的模型與是否被排除（FR-014、FR-015；依賴 T013）

**Checkpoint**: US1 可獨立測試，MVP 完成

---

## Phase 4: User Story 2 - 模型不能用時自動換下一個 (Priority: P1)

**Goal**: 同一個 driver 內依序換手，全都不能用時由 Claude 從未完成的任務繼續，不算失敗

**Independent Test**: 兩個假模型，第一個不能用 → 第二個接手；兩個都不能用 → Claude 接手，失敗次數不變

### Tests for User Story 2

- [ ] T015 [US2] 在 `tests/unit/test_sdd_drive_external.py` 新增 US2 測試：第一個 `exit-code`/`limit-text`/`tool-missing`/`no-work`/`no-progress` 後由第二個接手並有 `handover: true` 與英文 `reason`；全都不能用時由 `--model` 的 Claude 接手，`failures` 不變；做到一半換手時已勾選的任務不重做；每個模型一次 `run` 最多試一次；停住的工具被終止；其他工具的 `interrupted` 後下一次是 `run`；driver 消失後的接手（依賴 T014）

### Implementation for User Story 2

- [ ] T016 [US2] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作換手迴圈：`unavailable` 時重新讀取設定檔並試下一個未試過的模型，找不到工具記 `unavailable`（`tool-missing`），全都不能用時以 `--model` 啟動 Claude（`launch.fallback_model`），Claude 之後依 008 的規則（含用量上限的自動接續）；換手嘗試的 `reason` 由腳本以英文產生（D2、D9；依賴 T014）
- [ ] T017 [US2] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作留下的未提交變更的接手規則（指紋比對、driver 消失時往回略過 `unavailable`、`interrupted`、`launch-failed`，`leftovers` 在 `run`/`implement` 也可為 `true`）與 `watch` 往回包含 `handover` 為 `true` 的嘗試（D9、data-model；依賴 T016）
- [ ] T018 [US2] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 讓 Claude 接手時的工作說明附加「接手」段落（沒有其他模型的嘗試時與 008 完全相同）（contracts/skill.md「給 Claude 的工作說明」；依賴 T016）

**Checkpoint**: US1 與 US2 皆可獨立運作

---

## Phase 5: User Story 3 - 模型做失敗時停止，下次由 Claude 接手 (Priority: P1)

**Goal**: 做失敗時停止整個流程，不換手；下次 `/sdd-drive` 的 implement 由 Claude 修復

**Independent Test**: 其他模型留下未完成任務 → 流程停止、後面的 spec 沒開始；再次執行 → Claude implement

### Tests for User Story 3

- [ ] T019 [US3] 在 `tests/unit/test_sdd_drive_external.py` 新增 US3 測試：任務沒做完、改到不該改的檔案、測試不通過各自停止且不換手、後面的 spec 沒有開始；再次執行時 `next.repair` 為 `true`、`next.external.reason` 為 `failed-before`、implement 由 Claude 執行；任務已全部勾選但測試不通過時 `next_phase` 為 `implement`；Claude 做過後規則自動失效；`clear` 後又可使用其他模型；Claude 工作說明有「修復」段落（依賴 T017、T018）

### Implementation for User Story 3

- [ ] T020 [US3] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作 `spec_state` 的修復規則（在 008 規則之前檢查，plan 與 tasks 須已產生；最後一筆 `succeeded`/`failed`/`verify-failed` 的 implement 出自其他模型且失敗或之後測試不通過 → `next_phase: implement`、`state: failed`）與 `next.repair`；`failures` 不是空的就不允許 `--external`（D8；依賴 T017）
- [ ] T021 [US3] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 讓 Claude 的工作說明附加「修復」段落（寫出 `detail.code` 或測試不通過，先確認已勾選的任務真的做完）；`failed`、`verify-failed` 停止整個流程而不換手（FR-007；依賴 T020、T018）

**Checkpoint**: US1–US3 皆可獨立運作

---

## Phase 6: User Story 4 - 被排除或沒有設定的專案只用 Claude (Priority: P1)

**Goal**: 排除與沒有設定時啟動其他模型的次數為 0；設定檔損壞時停止

**Independent Test**: 被排除的專案、沒有設定檔、損壞的設定檔各執行一次

### Tests for User Story 4

- [ ] T022 [US4] 在 `tests/unit/test_sdd_drive_external.py` 新增 US4 測試：排除、無法辨識專案（`project-unknown`）、`invalid`/`conflict`/無法讀取（`models-invalid`，`claude` 啟動 0 次）、缺少 sdd-models（`models-dependency`）、沒有設定檔時行為與 008 相同、執行中才被排除（換手前重新檢查，記 `unavailable`/`not-allowed` 後由 Claude 接手；設定檔變無效時記錄後停止）（依賴 T017）

### Implementation for User Story 4

- [ ] T023 [US4] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作啟動每個其他模型前的重新檢查：第一筆在啟動前變成不允許時記 `unavailable`、`not-allowed` 再由 Claude 接手；設定檔變成無效時先記錄再以 Claude 的 `launch-failed`（`models-invalid`）結束且不啟動（D7、data-model 的「換手」；依賴 T017）

**Checkpoint**: 全部 user stories 可獨立運作

---

## Phase 7: Documentation & Polish

**Purpose**: 文件與跨故事檢查。T024–T027 改不同檔案，彼此可同時進行

- [ ] T024 [P] 更新 `home/skills/sdd-drive/SKILL.md`（英文）：通則規則 3 與 8、規則 9、Stage 1 的 `models-invalid`/`models-dependency` 與開始時的宣布、Stage 3 的各結果與新代碼 `history-rewritten`/`worker-timeout`、Stage 4 的 `next.repair`、Stage 5 的報告；frontmatter 不變且不向維護者提問（contracts/skill.md）
- [ ] T025 [P] 更新 `home/skills/sdd-drive/README.md`（繁體中文）：新增「使用其他模型」一節（設定方式、何時使用、換手、失敗後由 Claude 接手、排除、程式碼會傳給廠商、時限）；前置需求註明 `sdd-models`、`agy`、`copilot` 為選用；同步修正「模型的選擇」與「只需要 Claude Code」
- [ ] T026 [P] 更新 `home/skills/sdd-models/README.md`：移除「還不會使用這份設定」的說法
- [ ] T027 [P] 更新根目錄 `README.md` 的 `/sdd-drive` 與 `/sdd-models` 兩節：移除「還不會讀取這份設定」，`/sdd-drive` 補一句說明
- [ ] T028 更新 `tests/unit/test_sdd_drive_skill.py`：SKILL.md 與 README 的關鍵字與順序檢查（FR-014、FR-015、FR-017；skill 資料夾內仍恰好三個檔案；SKILL.md 不提及 `SDD_DRIVE_TOOLS`）；確認 `tests/unit/test_sdd_models.py` 的 `model_args` 預設行為不變（依賴 T001、T024、T025）
- [ ] T029 執行 `uv run --with pytest pytest` 確認全部通過（含 008、009 的既有測試），並依 quickstart.md 核對自動測試涵蓋 plan 的「需求與驗證方式」每一列（依賴所有前面的任務）

---

## Dependencies & Execution Order

### Phase Dependencies

- Phase 1 無依賴，T001 與 T002 可同時進行
- Phase 2 依賴 T001（T005 使用 `sdd_models`）；T003→T004/T005/T007→T006；T008 可與 T004–T007 同時進行（不同檔案）
- Phase 3–6 依賴 Phase 2；因都改同一支腳本，依序執行：US1 → US2 → US3 → US4
- T024–T027 只依賴 plan 與 contracts，可與腳本任務同時進行；T028、T029 最後

### User Story Dependencies

- **US1**：Foundational 之後即可開始；MVP
- **US2**：延伸 US1 的 driver（換手迴圈）
- **US3**：依賴 US1 的判定與 US2 的接手規則
- **US4**：依賴 US2 的重新檢查流程；`status` 部分的檢查已在 Phase 2

### Parallel Opportunities

- T001 ∥ T002
- T008 ∥ 腳本任務 T004–T007（不同檔案）
- T024 ∥ T025 ∥ T026 ∥ T027（不同檔案）；它們也可與 Phase 3–6 的腳本任務同時進行

## Parallel Example

```text
# Phase 1
Task: T001 sdd_models.py 的 model_args 新增 prompt
Task: T002 tests/unit/fixtures/sdd_drive/fake_worker.py

# Phase 7
Task: T024 home/skills/sdd-drive/SKILL.md
Task: T025 home/skills/sdd-drive/README.md
Task: T026 home/skills/sdd-models/README.md
Task: T027 README.md
```

## Implementation Strategy

### MVP First（只做 US1）

1. Phase 1、Phase 2
2. Phase 3（US1）→ 以假工具驗證 `run --external` 可完成 implement
3. 停下來驗證，再依序加入 US2、US3、US4

### Incremental Delivery

每個故事結束時都要讓 008 的既有測試與該故事的測試通過；沒有設定檔時行為與 008 相同（FR-010）。

## Notes

- 同一檔案的任務不標 [P]：`sdd_drive.py`（T003–T007、T010–T014、T016–T018、T020–T021、T023）與 `test_sdd_drive_external.py`（T008–T009、T015、T019、T022）
- **人工驗收**（quickstart.md 的 1–6 項）需要維護者與真實的 `agy`／`copilot` 登入，且會用掉額度，不列為任務，由維護者在實作完成後執行；第 1、2 項的結果若與 D4、D5 的假設不符，需調整 research.md
- push 後確認兩個平台（ubuntu-latest、windows-latest）的 CI 通過，由維護者在 push 後檢查，不列為任務
- 不修改 CI、spec.md、constitution、`.specify/` 與其他 spec 資料夾
