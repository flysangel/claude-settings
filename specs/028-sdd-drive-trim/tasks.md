# Tasks: sdd-drive 精簡並記錄自行決定的事項

**Input**: `specs/028-sdd-drive-trim/` 的 plan.md、spec.md、research.md、data-model.md、contracts/、quickstart.md

**Tests**: 依 [research.md](./research.md) R12 與原則 II，程式的修改與它的自動測試寫在同一個任務；Markdown 規則不寫檢查用詞的測試。

**路徑簡寫**（僅供本文件閱讀，都從專案根目錄起算）：

- `DRIVE` = `claude/skills/sdd-drive/scripts/sdd_drive.py`
- `SUPERVISE` = `orca/project-supervisor/skills/sdd-watch/scripts/supervise.py`
- `WATCH` = `orca/project-supervisor/skills/sdd-watch`

**共同限制**：程式只刪不重寫（research R11）；不修改 `sdd_grill.py` 與 `sdd_rebuild.py`；不對真正的家目錄部署，也不動本專案的 `.specify/sdd-drive/`。
T001 到 T007 每一個完成時，全部測試 MUST 通過：`uv run --with pytest --with pytest-xdist pytest -n auto`。

## Phase 1: Setup

沒有任務：不新增模組、相依或範本。

## Phase 2: Foundational

**目的**：讓 `sdd-drive` 不再依賴 `sdd-grill`，並先移除會擋住後續修改的用詞檢查。

- [X] T001 [P] 依 research R1：在 `claude/skills/sdd-drive/scripts/sdd_drive.py` 直接定義從 `sdd_grill.py` 搬來的函式與常數，刪除 `neighbour_path`、`load_grill`、`G()` 與 `dependency`；`orca/project-supervisor/skills/sdd-watch/scripts/supervise.py` 刪除 `grill()` 改由 `drive()` 取用，`drive()` 只在 `sdd_drive.py` 無法載入時回報 `dependency`；`tests/unit/test_sdd_secret_patterns.py` 也涵蓋 `sdd_drive.py`；`tests/conftest.py` 的 bot 不再部署 `sdd-grill`；修改 `tests/unit/test_sdd_drive.py`、`tests/unit/test_supervise.py`、`tests/unit/test_supervise_git.py`、`tests/unit/test_orca_bot.py` 中依賴舊行為的測試（缺少 `sdd-grill` 不再是 `dependency`）
- [X] T002 [P] 依 research R12：刪除 `tests/unit/test_sdd_drive_skill.py`，並從 `tests/unit/test_sdd_skills_agents.py` 的 `WORDING_CHECKED` 移除 `sdd-drive`（部署檢查仍涵蓋它）

**Checkpoint**：全部測試通過。

## Phase 3: User Story 1 - 登記與驗收照舊，附加功能移除 (P1) 🎯 MVP

**Goal**：移除套用追蹤、`clear`、schema 1、模型與理由、既有基準；登記與驗收不變弱（FR-001 到 FR-009）。

**Independent Test**：一份 spec 走完 plan、tasks、implement、測試、check 都經過登記與驗收；不實的完成、改動受保護檔案、第二個步驟、未做 check 仍被拒絕或不算完成。

- [X] T003 [US1] 依 research R2、contracts/cli.md 與 contracts/skill.md：在 `claude/skills/sdd-drive/scripts/sdd_drive.py` 移除 `keep-plan`、`plan-inputs.json` 的讀寫（仍認得它是自己的檔案，第一次寫入 `state.json` 後刪除）、`next.action: plan-input`、`status.plan_inputs`、`start`／`finish` 的 `plan_input`、快照的 `plan_items`（data-model.md `open-step.json.plan_items`，`open-step.json` 升為 schema 2）與 `plan-input`、`plan-input-invalid`、`secret` 結束原因；`plan-input.md` 仍受保護，plan 的工作說明在它是一般檔案時保留 `## Input for the plan`，不解析內容。同時移除 bot 一側的 `plan-input` 行動、提問種類、紅線與 `keep-plan`（`orca/project-supervisor/skills/sdd-watch/scripts/supervise.py`、`orca/project-supervisor/skills/sdd-watch/SKILL.md`、`orca/project-supervisor/skills/sdd-watch/README.md`、`orca/project-supervisor/SOUL.md`；既有紀錄中這種提問仍可讀取）。刪除 `tests/unit/test_sdd_drive_plan_input.py`，仍需要的受保護與工作說明情況移到 `tests/unit/test_sdd_drive_brief.py`（含「格式錯誤或 plan 後修改的 `plan-input.md` 不阻擋」）；修改 `tests/unit/test_sdd_drive.py`、`tests/unit/test_sdd_drive_state.py`、`tests/unit/test_sdd_drive_checklists.py`、`tests/unit/test_supervise.py`、`tests/unit/test_supervise_git.py`、`tests/unit/test_orca_bot.py`
- [X] T004 [US1] 依 research R5、R6 與 contracts/cli.md：在 `claude/skills/sdd-drive/scripts/sdd_drive.py` 移除 `clear`、schema 1 的轉換、`next.action: locked` 與舊版檔名（data-model.md `plan-inputs.json` 以外的 schema 1 檔案存在時為 `conflict`）；schema 1 一律 `state-unreadable`，`error` 依 contracts/cli.md 說明由維護者刪除 `.specify/sdd-drive/` 與後果。修改 `tests/unit/test_sdd_drive.py`、`tests/unit/test_sdd_drive_state.py`；`tests/unit/test_supervise.py`、`tests/unit/test_supervise_git.py`、`tests/unit/test_orca_bot.py` 中受影響者一併修改
- [X] T005 [US1] 依 research R3、R4、R5：在 `claude/skills/sdd-drive/scripts/sdd_drive.py` 將 `state.json` 升為 schema 3（data-model.md `state.json.schema`、`state.json.attempts`、`state.json.tests`），移除 data-model.md `state.json.baseline`、`state.json.baseline_reset`、`attempts.model`、`attempts.reason`，以及 `--model`、`--reason`、`status` 的 `hints` 與 `specs[].baseline`；讀到 schema 2 時在記憶體中轉換，`status` 不寫入，下一次寫入才存成 schema 3；完成的判定依 data-model.md 第 4 節，所有 spec 相同。bot 一側：`orca/project-supervisor/skills/sdd-watch/scripts/supervise.py` 的 `dispatch` 改收 `--model`、`--reason`（事件欄位不變），`orca/project-supervisor/skills/sdd-watch/SKILL.md` 與 `orca/project-supervisor/skills/sdd-watch/README.md` 改寫 `start`、`dispatch` 的用法並刪除 `hints`。在 `tests/unit/test_sdd_drive_state.py` 新增 schema 2 轉換與寫入（含未結束的步驟仍未結束）與沒有基準的測試；修改 `tests/conftest.py`、`tests/unit/test_sdd_drive.py`、`tests/unit/test_sdd_drive_brief.py`、`tests/unit/test_sdd_drive_checklists.py`、`tests/unit/test_supervise.py`、`tests/unit/test_supervise_git.py`、`tests/unit/test_orca_bot.py`（含 `dispatch` 帶入模型與理由；FR-004 到 FR-006 的測試仍在）

**Checkpoint**：US1 完成，全部測試通過。

## Phase 4: User Story 2 - 實作時記下自行決定的事項 (P1)

**Goal**：implement 的執行者把自行決定的事項記在 `specs/<name>/decisions.md` 並提交（FR-010 到 FR-019）。

**Independent Test**：只有 implement 的工作說明含紀錄的規則與格式；check 步驟改動 `decisions.md` 不判失敗，未提交仍是 `uncommitted`。

- [X] T006 [US2] 依 contracts/cli.md「工作說明」第 1 到 4 項、contracts/decisions.md 與 research R7、R8：在 `claude/skills/sdd-drive/scripts/sdd_drive.py` 的 implement 工作說明加上英文的 `## Decisions of your own` 一節（固定的中文標題文字照 contracts/decisions.md），並在平行任務規則中要求 subagent 不寫該檔、於回報附上內容、由執行者接受任務時記入同一個 commit；欄位規則見 data-model.md 第 3 節 `decisions.md` 的 `編號`、`類別`、`決定與檔案`、`文件的空白`、`比較過的做法`、`理由`；plan、tasks、check 的工作說明不提。在 `tests/unit/test_sdd_drive_brief.py` 測試依步驟與 git 含有或不含該節，不逐字比對規則
- [X] T007 [US2] 依 research R9 與 contracts/cli.md「驗收」：在 `claude/skills/sdd-drive/scripts/sdd_drive.py` 的 check 驗收中，本 spec 的 `decisions.md` 不列入 `check-touched-files`，「沒有漏做卻多了 commit」只在它的內容也沒有變時才判為問題；不新增 `problems` 代碼，不解析該檔。在 `tests/unit/test_sdd_drive.py` 測試：改動並提交不判失敗、同時改其他檔案仍失敗、未提交是 `uncommitted`、沒有該檔不影響驗收、別的 spec 的 `decisions.md` 仍列入

**Checkpoint**：US2 的程式行為完成，全部測試通過。

## Phase 5: User Story 3 - 結束時看到完整的清單 (P2)

**Goal**：`/sdd-drive` 結束時依類別列出全部事項，做到提交就停（FR-020、FR-021）。

**Independent Test**：依 quickstart 情境 4 審閱規則與實際回報。

- [X] T008 [P] [US3] 依 contracts/skill.md 全文改寫英文的 `claude/skills/sdd-drive/SKILL.md`：刪除「移除」一節列的指令、規則與階段；套用「修改」表（選模型只留一張表、不 commit／push／開 PR、`state-unreadable`、舊 spec）；加入「結束回報新增的一節」1 到 6 項；兩家只有既有的 Agent differences 表不同

## Phase 6: Polish

- [X] T009 [P] 依 contracts/skill.md 與 contracts/cli.md 改寫繁體中文的 `claude/skills/sdd-drive/README.md`：移除已刪除的功能，說明 `decisions.md`、結束回報、沒有基準與舊紀錄的轉換、`state-unreadable` 的處理
- [X] T010 [P] 更新專案根目錄的 `README.md`：`/sdd-drive` 的說明（移除基準與 `plan-input.md` 停止流程、加入自行決定的事項與不推送），以及 bot 紅線中的 `plan-input.md` 項目
- [X] T011 在專案根目錄執行全部測試與 `specs/028-sdd-drive-trim/quickstart.md`「自動測試」一節的 `git grep`（預期只剩辨識並刪除 `plan-inputs.json` 與讀取 schema 2 的部分），在 `claude/skills/sdd-drive/` 與 `orca/` 修掉其他殘留；T008 到 T010 之後執行

## Dependencies & Execution Order

- T001、T002 先做，彼此獨立。
- T003 → T004 → T005 → T006 → T007：都改 `sdd_drive.py` 或同一批測試，必須依序。
- US2 依賴 US1（同一個檔案）；US3 的規則與兩份 README 依賴 T003 到 T007 定下的行為。
- T008、T009、T010 改不同檔案，可同時做；T011 最後。

## Parallel Example

```text
Foundational：T001、T002
文件：T008、T009、T010
```

US1、US2 內沒有可平行的任務。

## Implementation Strategy

1. MVP：Phase 2 加 US1，完成後 `sdd-drive` 與 bot 可照舊運作。
2. 加上 US2，紀錄開始產生。
3. 加上 US3 與 Polish，維護者在結束時看到清單。US1 到 US3 應一起合併，避免 `SKILL.md` 與程式不一致。

## Notes

以下需要維護者或 push 之後才能完成，不是任務：

- 依 [quickstart.md](./quickstart.md) 情境 1 到 5 在暫存專案做手動驗收（含 agy 與另一個平台）。
- 部署新版 skill：由維護者在沒有未結束步驟時以 `tools/setup.sh` 或 `tools/setup.ps1` 進行。
- push 之後確認 Linux 與 Windows 的 CI 通過。
- 移除既有基準後，本專案 001 到 022 會變成未完成（research R4）；部署前由維護者決定如何處置。
- `sdd_grill.py` 的同名函式在 029 刪除前會短暫重複（research R1）。
