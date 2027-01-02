# Implementation Plan: sdd-drive 精簡並記錄自行決定的事項

**Branch**: `028-sdd-drive-trim` | **Date**: 2027-01-02 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/028-sdd-drive-trim/spec.md`，以及 [plan-input.md](./plan-input.md)

## Summary

- 保留登記、驗收、親自測試、放棄與紀錄，程式只刪不重寫。
- 移除技術內容的套用追蹤與 `keep-plan`、模型與理由的紀錄、既有基準，以及因此失去用途的 `clear` 與 schema 1 轉換。
- 把仍需要的 `sdd_grill.py` 函式搬進 `sdd_drive.py`，`supervise.py` 改由它取用，讓 029 可以刪除 `sdd_grill.py`。
- implement 的工作說明要求把自行決定的事項記在 `specs/<name>/decisions.md`；`/sdd-drive` 結束時依類別列出。這部分是規則，不驗收內容。

**需要維護者注意**：移除既有基準後，沒有對照檢查紀錄的舊 spec 都會變成未完成並排在前面；本專案有 20 份（[research.md](./research.md) R4）。
這是 FR-009 的規定，本功能照做。

## Technical Context

**Language/Version**: Python 3.11 以上；Markdown 規則

**Primary Dependencies**: Python 標準函式庫、`uv`、`git`；Spec Kit 的 `speckit-*` skill

**Storage**: `.specify/sdd-drive/` 的 JSON（不入庫）；`specs/<name>/decisions.md`（入庫）。見 [data-model.md](./data-model.md)

**Testing**: `uv run --with pytest --with pytest-xdist pytest -n auto`；規則文件不寫自動測試，以 [quickstart.md](./quickstart.md) 驗證

**Target Platform**: Linux 與 Windows；Claude 與 agy

**Project Type**: agent skill（規則文件加一支 CLI 腳本）

**Performance Goals**: 無特別要求

**Constraints**: 驗收不得變弱；bot 在合併後立即使用新介面，兩側必須在同一份 spec 改好；實作期間不對真正的家目錄部署，也不動本專案的 `.specify/sdd-drive/`

**Scale/Scope**: 一個 skill、bot 一側的最小修改；一位維護者的數個專案

沒有未解的 NEEDS CLARIFICATION。

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 原則 | 設計如何符合 | Phase 0 前 | Phase 1 後 |
|---|---|---|---|
| I. 只包裝、不修改 Spec Kit | 紀錄的要求寫在本專案的工作說明，不改 `speckit-implement`；步驟仍由官方 skill 執行 | 通過 | 通過 |
| II. Windows 與 Linux 完全對等 | 程式有自動測試並在兩個平台的 CI 執行；刪除檢查 `sdd-drive` 用詞的測試 | 通過 | 通過 |
| III. 保護既有檔案 | 只刪除自己的 `plan-inputs.json`；有外來檔案仍是 `conflict`；無法讀取的紀錄由維護者刪除 | 通過 | 通過 |
| IV. 先確認再寫入 | 不產生 constitution 或 spec；兩者仍受保護 | 通過 | 通過 |
| V. 個人使用、repo 公開 | 不新增選項；機密樣式保留；`decisions.md` 規定不寫機密、信箱與機器路徑 | 通過 | 通過 |
| VI. 文件語言 | `SKILL.md` 與工作說明的規則為英文；README 與 `decisions.md` 為繁體中文，工作說明只引用後者固定的標題文字 | 通過 | 通過 |
| VII. uv 與標準函式庫 | 不新增相依 | 通過 | 通過 |
| VIII. SDD 流程與監督分層 | 判定仍由 `sdd-drive`；不啟動模型；兩家與 bot 的 worker 使用同一套介面；`/sdd-drive` 不 push、不開 PR | 通過 | 通過 |
| IX. 程式與規則的分界 | 每個保留的程式符合哪一項見 research R11；記錄、排序與回報都是規則 | 通過 | 通過 |

沒有違反事項，不需要 Complexity Tracking。

## Project Structure

### Documentation (this feature)

```text
specs/028-sdd-drive-trim/
├── plan-input.md        # 既有，不修改
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── cli.md           # sdd_drive.py 的介面與工作說明
│   ├── decisions.md     # 自行決定事項的格式與類別
│   └── skill.md         # /sdd-drive 的規則與 bot 一側的最小修改
└── tasks.md             # 由 /speckit-tasks 產生
```

### Source Code (repository root)

```text
claude/skills/sdd-drive/
├── SKILL.md                     # 刪除移除的功能，加入結束回報
├── README.md                    # 同步改寫
└── scripts/sdd_drive.py         # 搬入函式、刪除功能、schema 3、工作說明
orca/project-supervisor/
├── SOUL.md                      # 刪除 plan-input 紅線
└── skills/sdd-watch/
    ├── SKILL.md、README.md      # start、dispatch 的用法；刪除 plan-input 與 keep-plan
    └── scripts/supervise.py     # 改由 drive() 取用函式；dispatch 參數；刪除 plan-input
tests/
├── conftest.py                  # start、dispatch 的輔助函式；bot 不再需要 sdd-grill
└── unit/
    ├── test_sdd_drive.py、test_sdd_drive_state.py、test_sdd_drive_brief.py、test_sdd_drive_checklists.py   # 跟著修改
    ├── test_sdd_drive_plan_input.py、test_sdd_drive_skill.py   # 刪除
    ├── test_sdd_skills_agents.py                               # 用詞檢查不再涵蓋 sdd-drive
    ├── test_sdd_secret_patterns.py                             # 也涵蓋 sdd_drive.py
    └── test_supervise.py、test_supervise_git.py、test_orca_bot.py   # 跟著修改
README.md                        # /sdd-drive、bot 紅線與基準的說明
```

**Structure Decision**: 不新增模組。`sdd_drive.py` 維持單一檔案，`supervise.py` 沿用既有的載入方式。
`sdd_grill.py` 與 `sdd_rebuild.py` 不修改，由 029 處理。`specs/<name>/decisions.md` 由執行者建立，不需要範本檔。
