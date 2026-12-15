---

description: "009 sdd-drive 平行執行任務的 tasks"
---

# Tasks: sdd-drive 在 implement 階段平行執行可平行的任務

**Input**: `/specs/009-sdd-drive-parallel-tasks/` 的 plan.md、spec.md、research.md、data-model.md、contracts/cli.md、contracts/skill.md、quickstart.md

**Prerequisites**: plan.md、spec.md

**Tests**: plan.md 規定以 pytest 單元測試（真實 git、假的 `claude`）覆蓋，因此包含測試任務。

**Organization**: 依 user story 分組。腳本集中在單一檔案 `home/skills/sdd-drive/scripts/sdd_drive.py`，
所以改它的任務彼此不標 `[P]`（會改同一檔案）；測試與文件在不同檔案的任務才標 `[P]`。

## Format: `[ID] [P?] [Story] Description`

## Path Conventions

- 腳本：`home/skills/sdd-drive/scripts/sdd_drive.py`
- Skill 文件：`home/skills/sdd-drive/SKILL.md`、`home/skills/sdd-drive/README.md`、`README.md`
- 測試：`tests/unit/`；假的 claude：`tests/unit/fixtures/sdd_drive/fake_claude.py`

## Phase 1: Setup

- [X] T001 閱讀 `specs/008-sdd-drive` 的 data-model.md 與 contracts，並在 `home/skills/sdd-drive/scripts/sdd_drive.py` 找出 `TASK_LINE`、`state.json` 的讀寫與鎖、`_drive`、`clear`、輸出組裝的位置，作為後續修改的依據（不改檔）
- [X] T002 [P] 在 `tests/unit/fixtures/sdd_drive/fake_claude.py` 讓假的 `claude` 辨認用量探測（`--tools ""` 且 system prompt 為 `Reply OK.`），依環境變數回覆含 `rate_limit_event.rate_limit_info.unifiedWindows.five_hour`（與 `seven_day`）的 stream-json，或模擬失敗／無此欄位

## Phase 2: Foundational（所有 user story 共用）

**⚠️ 完成前不得開始 user story**

- [X] T003 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作 `batches.json` 的讀、驗證與原子寫入，結構依 data-model.md 的 `batches.json`、`run`、`batch`（含 `batch.id`、`batch.remaining_percent`、`batch.cap`、`batch.tasks`、`batch.tasks[].model`、`batch.tasks[].files`、`batch.tasks[].result`、`batch.warnings` 與 `run.parallel_open`、`run.unbatched`）；讀不懂時不覆寫並回 `batches-unreadable`（結束碼 3）；把它與暫存檔加入 skill 自己的檔案清單，使其不被判為 `conflict`
- [X] T004 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作路徑正規化與檔案衝突判定（`\`→`/`、去 `./`、合併 `/`、去結尾 `/`、轉小寫；相同或上層目錄為衝突）與「`[P]` 緊接在任務編號之後」的判定
- [X] T005 [P] 在新檔案 `tests/unit/test_sdd_drive_batches.py` 加入 `batches.json` 讀寫驗證、路徑正規化與衝突、`[P]` 判定的測試（含大小寫、上層目錄、描述文字中的 `[P]` 不算）

**Checkpoint**: 基礎就緒

## Phase 3: User Story 2 - 依剩餘用量自動調整同時執行的數量 (Priority: P1)

**Goal**: 每批開始前探測 5 小時用量並算出上限。

**Independent Test**: 剩餘 80、79、50、49、30、29、10、0 與查不到時，`cap` 符合 data-model.md 的上限表；7 天用量不影響結果。

（排在 US1 之前，因為 `batch-start` 依賴它。）

- [X] T006 [US2] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作用量探測：以 008 的 `claude` 指令（含 `SDD_DRIVE_CLAUDE`）、stdin 傳提示、逾時 60 秒、contracts/cli.md 規定的參數；只讀最後一則含 `unifiedWindows.five_hour` 的 `rate_limit_event` 的 `utilization` 與 `status`；任何失敗回傳「查不到」（`None`）
- [X] T007 [US2] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作 `cap` 的計算：依 data-model.md「上限的計算」（≥80→`null`、≥50→5、≥30→2、其餘→1、查不到→2），只看 `five_hour`
- [X] T008 [P] [US2] 在 `tests/unit/test_sdd_drive_batches.py` 加入探測與 `cap` 的測試：所有界限值、查不到的各種情況、7 天用量快用完時結果不變、探測不保存其他輸出

**Checkpoint**: 上限可獨立測試

## Phase 4: User Story 1 - 同一份 spec 的可平行任務同時進行 (Priority: P1) 🎯 MVP

**Goal**: implement 子 session 以批次平行執行 `[P]` 任務，並留下紀錄供回報。

**Independent Test**: 假的子 session 走完批次；`[P]` 任務在同一批、衝突任務在不同批、依序任務不進批次；回報列出每一批。

- [X] T009 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作 `batch-start`：讀 stdin JSON、驗證全部候選（`bad-json`、`duplicate`、`unknown-task`、`already-done`、`not-parallel`、`bad-files`、`bad-model`、`model-too-strong`，模型強弱 `haiku < sonnet < opus < fable`，與子 session 同級正規化為 `inherit`）→ 關閉較早嘗試的批次 → 探測 → 算 `cap` → 依序挑選（`file-conflict`、`cap` 進 `deferred`）→ 寫入 → 輸出 contracts/cli.md 的 JSON；前提檢查回 `not-implementing`、`batch-open`、`batch-stopped`；記錄 `head`、`branch`、`tasks_hash`
- [X] T010 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 實作 `batch-end`（`--done`、`--failed`、`--interrupted`）：批次內每個任務恰好出現一次（`missing-result`、`no-batch`）、計算 `warnings`（`head-moved`、`branch-changed`、`tasks-changed`）、輸出 `next`（`failed` 非空或含 `branch-changed` 時為 `stop`）；並在 argparse 註冊兩個指令
- [X] T011 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 變更 `_drive`（只限 implement）：啟動前關閉舊批次並寫入 `run`（含 `parallel_open`）；加上 `--agents` JSON 的 `sdd-task`（contracts/skill.md 的欄位與必含 prompt）；環境加 `SDD_DRIVE_SCRIPT`、移除 `CLAUDE_CODE_SUBAGENT_MODEL` 與 `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`；結束後算 `unbatched` 並關閉仍 open 的批次（無結果者為 `interrupted`）；`batches.json` 無法讀取時不覆寫、照常執行；plan、tasks、check 不變
- [X] T012 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 於 `run`、`watch` 的 `attempts[]`、`status` 的 `last_attempt`、`finalize` 輸出新增 `batches` 與 `unbatched`（非 implement 為 `[]`／`null`，無法讀取為 `null`），並讓 `clear` 刪除 `batches.json`
- [X] T013 [US1] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 更新 implement 的工作說明，涵蓋 contracts/skill.md「implement 的工作說明」第 1–8 點（依序任務自己做、`[P]` 以批次、`batch-start` 範例含 `files` 須列測試檔、同一則訊息發出 Agent 呼叫、`batch-end`、勾選與 commit 只由子 session、模型規則、非 git 時省略 commit）
- [X] T014 [P] [US1] 在 `tests/unit/test_sdd_drive_batches.py` 加入 `batch-start`／`batch-end` 的測試：每種 `reason` 與 `detail`、每次重新探測（兩批之間用量改變）、挑選不超過上限、衝突不同批、`warnings`、`model-too-strong`、較早嘗試的批次關閉為 `interrupted`
- [X] T015 [P] [US1] 在 `tests/unit/test_sdd_drive.py` 加入測試：implement 的工作說明與啟動參數（`--agents`、環境變數）、plan／tasks／check 的啟動參數不變、輸出的 `batches`／`unbatched`、`clear` 刪除 `batches.json`、既有 `state.json` 仍可讀取；必要時擴充 `tests/unit/fixtures/sdd_drive/fake_claude.py` 讓假的子 session 在 implement 中呼叫批次指令
- [X] T016 [P] [US1] 在 `home/skills/sdd-drive/SKILL.md` 依 contracts/skill.md「SKILL.md」：註明 `batch-start`、`batch-end` 只給 implement 子 session、通則 8（子 session 模型為 subagent 上限）、階段 1／2／3 逐批回報任務、`cap`、剩餘用量（`null` 說明查不到所以上限 2）、各任務模型與結果與 `warnings`、`unbatched`、`batches: null` 的說明、階段 5 的結束報告含所有批次
- [X] T017 [P] [US1] 在 `tests/unit/test_sdd_drive_skill.py` 加入 SKILL.md 與 README 必含內容的檢查，並確認 skill 資料夾仍只有三個檔案

**Checkpoint**: US1 與 US2 可獨立運作（MVP）

## Phase 5: User Story 3 - 部分任務失敗時保留成果並停止 (Priority: P1)

**Goal**: 同批有失敗時保留成功成果、不開始新任務、停止並回報；再次啟動只做未完成者。

**Independent Test**: 一批 3 個任務 1 個失敗：另 2 個勾選並 commit、沒有新批次、以失敗停止；修正後只做未完成。

- [X] T018 [US3] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 補強失敗與中斷規則：同一 `attempt` 有 `failed` 或 `branch-changed` 後 `batch-start` 回 `batch-stopped`；中斷不計入失敗次數、沿用 008 的接續與自動接續；在 implement 工作說明補上第 3、4、6 點（失敗任務變更放獨立 commit 並註明未完成、`branch-changed` 不 commit、同任務第二次 `interrupted` 以 `failed`、`tooling` 回報、開始前先檢查檔案現況）
- [X] T019 [P] [US3] 在 `tests/unit/test_sdd_drive_batches.py` 加入失敗與中斷的測試：失敗後不能再開始批次、`next: stop`、`interrupted` 不增加失敗次數、已勾選任務不重做（`already-done`）、較早嘗試留下的批次
- [X] T020 [P] [US3] 在 `tests/unit/test_sdd_drive.py` 加入以假的子 session 模擬「一批 3 個任務 1 個失敗」的測試，確認結果分類與輸出列出完成與失敗的任務
- [X] T021 [P] [US3] 在 `home/skills/sdd-drive/SKILL.md` 補上階段 3 的 `failed`（implement 時另列完成與失敗的任務，並說明未完成的變更在獨立 commit）

**Checkpoint**: US3 可獨立測試

## Phase 6: User Story 4 - 拆出更適合平行的任務 (Priority: P2)

**Goal**: tasks 階段在設計允許時拆出改不同檔案、互不相依的 `[P]` 任務。

**Independent Test**: tasks 的工作說明包含 contracts/skill.md 的必含事項；plan 的工作說明不變。

- [X] T022 [US4] 在 `home/skills/sdd-drive/scripts/sdd_drive.py` 更新 tasks 的工作說明（設計允許時拆成不同檔案、互不相依的任務並標 `[P]`，格式 `- [X] T001 [P] Description with the file path`；每個任務寫出會改的檔案、同檔案不得都標 `[P]`；不得為平行修改 plan.md 或設計）
- [X] T023 [P] [US4] 在 `tests/unit/test_sdd_drive.py` 加入 tasks 工作說明必含事項的測試，並確認 plan 與 check 的工作說明與啟動參數不變

## Phase 7: Polish & Cross-Cutting

- [X] T024 [P] 在 `home/skills/sdd-drive/README.md` 以繁體中文說明平行執行、上限表、失敗時的處理、每批一次的用量探測與 `batches.json`
- [X] T025 [P] 在 `README.md` 加一句平行執行的說明
- [X] T026 執行 `uv run --with pytest pytest` 確認全部通過，修正失敗；並確認 diff 沒有絕對路徑與機密、沒有修改 `.specify/` 與 Spec Kit 檔案

## Dependencies & Execution Order

- Phase 1 → Phase 2 → US2（Phase 3）→ US1（Phase 4）→ US3（Phase 5）→ US4（Phase 6）→ Polish
- 改 `sdd_drive.py` 的任務（T003、T004、T006、T007、T009–T013、T018、T022）會改同一檔案，不平行，依編號順序進行
- 標 `[P]` 的測試與文件任務改的是不同檔案，但需等其對應的實作完成後才能驗證通過；T014 與 T015 都改不同檔，可同時進行
- T002 可與 T001 同時進行

### Parallel Example

```text
T002 fake_claude.py ∥ T001 閱讀
T014 test_sdd_drive_batches.py ∥ T015 test_sdd_drive.py ∥ T016 SKILL.md ∥ T017 test_sdd_drive_skill.py
T024 home/skills/sdd-drive/README.md ∥ T025 README.md
```

## Implementation Strategy

- **MVP**：Phase 1–4（US1 + US2）。其後 US3 補齊失敗處理，US4 只動工作說明。
- 每完成一個階段就 commit 並執行對應測試。

## Notes

- 需要維護者或 push 才能完成的項目，不列為任務：
  - quickstart.md 的人工驗收 1–8（真實子 session 與 subagent，其中 8 在 Windows 進行）。
  - push 後確認 CI 的 `test` job 在 `ubuntu-latest` 與 `windows-latest` 通過。
- 本 spec 沒有 `speckit-implement` 以外的外部相依；不修改 Spec Kit 檔案與 CI。
