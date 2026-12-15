---

description: "009-sdd-models 的任務清單"
---

# Tasks: sdd-models 選擇並測試 sdd-drive 可用的模型

**Input**: `/specs/009-sdd-models/` 的 plan.md、spec.md、research.md、data-model.md、contracts/cli.md、contracts/skill.md、quickstart.md

**Tests**: plan.md 要求自動測試（pytest，以假的工具取代 `agy` 與 `copilot`），因此包含測試任務。

**Organization**: 依使用者故事分組。`sdd_models.py` 是單一檔案，所有改它的任務（含 `test_sdd_models.py`）互相依序，不標 [P]；
SKILL.md、README、假工具與內容檢查測試各自是不同檔案，可平行。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 可與其他任務同時進行（不同檔案、不互相依賴）
- 腳本一律放 `home/skills/sdd-models/scripts/sdd_models.py`；欄位限制以 `data-model.md` 為準，不在此重述

## Phase 1: Setup

- [X] T001 建立資料夾 `home/skills/sdd-models/scripts/`、`tests/unit/fixtures/sdd_models/`，並在 `home/skills/sdd-models/scripts/sdd_models.py` 放入 uv inline metadata（Python 3.11+）、`main()` 骨架（接受使用者目錄、目前目錄、工具指令、時限參數，見 plan.md Structure Decision）與 `argparse` 子指令 `check`、`apply`、`exclude`、`include`、`reset`
- [X] T002 [P] 在 `tests/unit/fixtures/sdd_models/fake_tool.py` 寫假的 `agy` 與 `copilot`：依情境成功、失敗、謊稱完成、停住（逾時），並提供 `models`／`help config` 的假輸出；Windows 以 `.cmd` 包裝（research.md D3、D5）

## Phase 2: Foundational（阻擋所有使用者故事）

- [X] T003 在 `home/skills/sdd-models/scripts/sdd_models.py` 實作共通輸出（stdout 單一 JSON、`error`／`reason`、結束碼表，見 contracts/cli.md）、以 `importlib` 載入相鄰 `sdd-grill/scripts/sdd_grill.py` 的機密樣式（缺少時 `dependency`、結束碼 3），以及輸出的機密取代（D14）
- [X] T004 在 `home/skills/sdd-models/scripts/sdd_models.py` 實作設定檔讀寫：`load_config(home)` 的四種狀態（`absent`、`valid`、`invalid`、`conflict`）、欄位驗證（data-model.md `設定檔`：`tool`、`schema`、`updated_at`、`tested_at`、`added_at`、`models`、`models[].tool`、`models[].model`、`excluded[].path`、`excluded[].root_commit`）、同資料夾暫存檔的原子取代、寫入前重新讀取（D9、D12、D13）
- [X] T005 在 `home/skills/sdd-models/scripts/sdd_models.py` 實作專案身分（`cwd`、`path`、`root_commit`，data-model.md `專案的身分`；D10）與 `find_exclusion(config, root)`／`ProjectUnknown`（D15）
- [X] T006 在 `tests/unit/test_sdd_models.py` 寫基礎測試：輸出格式與結束碼、機密取代、四種設定檔狀態、原子寫入、載入腳本無副作用、`dependency`

**Checkpoint**: 設定檔與專案身分可用，使用者故事可開始。

## Phase 3: User Story 1 - 挑選並測試模型，產生設定檔 (Priority: P1) 🎯 MVP

**Goal**: 列出可用工具，依順序測試模型，只把通過的寫入 `~/.claude/sdd-models.json`。

**Independent Test**: 以假工具挑選一個能用與一個不存在的模型，設定檔只含能用的，並回報 `unknown-model`。

- [X] T007 [US1] 在 `home/skills/sdd-models/scripts/sdd_models.py` 實作 `check` 的 `tools`：固定列出 `agy`、`copilot`、`claude`；`agy models` 與 `copilot help config` 各 60 秒限制、清單解析失敗填 `models_error`；`claude` 不可挑選、`selectable_found`（D3、D4、D7）
- [X] T008 [US1] 在 `home/skills/sdd-models/scripts/sdd_models.py` 實作 `apply`：參數驗證（重複、超過 10 個、`claude`、名稱格式，`usage`）、暫存資料夾測試（修改 `note.txt`、執行 `proof.py`）、依序判定 `code`（data-model.md `測試結果`）、300 秒逾時並終止行程樹（Windows 與 POSIX 各自處理）、`unknown-model` 先以清單擋下、結果輸出 `results`（D2、D5、D6、D7、D8）
- [X] T009 [US1] 在 `home/skills/sdd-models/scripts/sdd_models.py` 實作 `apply` 的寫入：測試完重新讀取設定檔，至少一個通過才以通過者取代 `models`（保留順序與 `excluded`）；`all-failed` 不改檔且 `absent` 時不建立；寫入前遇 `conflict`／`invalid` 以該 `reason` 結束（D2、D13）
- [X] T010 [US1] 在 `tests/unit/test_sdd_models.py` 加入 `check` 與 `apply` 測試：工具找到／沒找到／清單解析失敗、每一種 `code`、模型謊稱完成、部分通過、全部失敗、測試中被終止、順序保留、專案資料夾不變
- [X] T011 [P] [US1] 寫 `home/skills/sdd-models/SKILL.md`（英文，frontmatter 與流程 1–5 依 contracts/skill.md，含外傳與額度說明）
- [X] T012 [P] [US1] 寫 `home/skills/sdd-models/README.md`（繁體中文：用法、設定檔位置、前置需求、外傳與額度的說明）
- [X] T013 [P] [US1] 在 `tests/unit/test_sdd_models_skill.py` 寫 SKILL.md 與 README 的內容檢查：frontmatter、通則、流程順序、語言、無機器專屬路徑與憑證（FR-001、FR-006、FR-010、FR-013、FR-014、FR-017）

**Checkpoint**: `/sdd-models` 可挑選、測試並寫入設定檔。

## Phase 4: User Story 2 - 排除不能外傳的專案 (Priority: P2)

**Goal**: `exclude`／`include` 管理只能用 Claude 的專案。

**Independent Test**: 排除一個專案後它顯示被排除、另一個沒有；`include` 後恢復。

- [ ] T014 [US2] 在 `home/skills/sdd-models/scripts/sdd_models.py` 實作 `exclude`、`include`：`--project` 規則、`absent` 時建立 `models` 為空的檔案、重複執行 `changed: false` 且不寫入、`project-unknown`、`still-excluded`、`excluded[].path` 以 `os.path.normcase` 比較不重複（D10、D11）；`check` 輸出 `project` 區塊
- [ ] T015 [US2] 在 `tests/unit/test_sdd_models.py` 加入排除測試：worktree、子目錄、搬移、clone、非 git、無關專案、無法辨識、`still-excluded`、`include` 舊路徑、重複執行、另一專案讀到同一份
- [ ] T016 [P] [US2] 在 `home/skills/sdd-models/SKILL.md` 補上流程 6（`exclude`／`include` 的確認與回報）；並在 `tests/unit/test_sdd_models_skill.py` 加入對應檢查（兩個檔案由同一任務修改，不與 T011、T013 平行，須在其後執行）

**Checkpoint**: 專案可排除與恢復。

## Phase 5: User Story 3 - 重新設定 (Priority: P3)

**Goal**: 重新執行時先顯示目前設定；取消不改檔；壞檔可 `reset`。

**Independent Test**: 已有設定檔時中途取消內容不變；完成後被新結果取代。

- [ ] T017 [US3] 在 `home/skills/sdd-models/scripts/sdd_models.py` 實作 `reset`：僅 `invalid` 可用（否則 `nothing-to-reset`）、原檔改名為 `sdd-models.json.<UTC 時間>.bak`、寫入空 `models` 與仍有效的 `excluded`、輸出 `dropped_exclusions`（D12）；`check` 在 `conflict`／`invalid` 仍以 0 結束
- [ ] T018 [US3] 在 `tests/unit/test_sdd_models.py` 加入 `reset`、`conflict`（symlink、非一般檔案、`{}`）、`invalid`、重新 `apply` 取代清單、測試期間設定檔被改變的測試
- [ ] T019 [US3] 在 `home/skills/sdd-models/SKILL.md` 補上流程 1 的 `conflict`／`invalid` 處理與流程 2 顯示目前設定、`selectable_found` 為 0 的說明；並在 `tests/unit/test_sdd_models_skill.py` 加入對應檢查（在 T016 之後執行）

**Checkpoint**: 三個使用者故事皆可獨立運作。

## Phase 6: Polish

- [ ] T020 [P] 更新 repo 根目錄 `README.md`：目前狀態與新增 `/sdd-models` 一節（用法、設定檔、排除）
- [ ] T021 執行 `uv run --with pytest pytest`，修正失敗；確認既有測試（含 `tests/unit/test_deploy.py`）涵蓋或不受新增 skill 影響，必要時調整 `tests/unit/test_sdd_models.py`

## Dependencies & Execution Order

- Phase 1 → Phase 2 → 使用者故事 → Polish。
- T002 與 T001 之後的腳本任務不同檔案，可平行。T003–T005 同檔，依序；T006 在其後。
- US1 腳本 T007→T008→T009→T010 依序；T011、T012、T013 與腳本任務平行（T013 在 T011、T012 之後）。
- US2 依賴 Foundational（T005）；腳本任務在 US1 腳本任務之後（同檔）。US3 同理。
- T016、T019 與 T011、T013 改同一批檔案，依序執行。

## Parallel Example

```text
T001 完成後：T002（fake_tool.py）可與 T003 平行
US1：T011（SKILL.md）、T012（README.md）可與 T007–T010（腳本與腳本測試）同時進行
Polish：T020（README.md）可與 T017–T019 同時進行
```

## Implementation Strategy

- MVP：Phase 1–3（US1）。完成後 `/sdd-models` 已能測試並寫入設定檔，可先做 quickstart 人工驗收 1。
- 其後依序加入 US2、US3，每階段跑自動測試。

## Notes

- 人工驗收（quickstart.md 第 1–8 項，需實際安裝並登入 `agy`／`copilot`，會用掉額度）由維護者進行，不列為任務；`agy` 與 `copilot` 的啟動參數若與實際不符，只需修改工具表（plan.md 風險 1）。
- 推送後確認兩個平台 CI 的 `test` job 通過，由維護者處理。
- 本 spec 不修改 `/sdd-drive`；讀取設定檔屬於 spec 010。
- 欄位約束的實作任務以 `data-model.md` 的 `Entity.field` 為準（見 T004）。
