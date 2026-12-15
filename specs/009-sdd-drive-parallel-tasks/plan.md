# Implementation Plan: sdd-drive 在 implement 階段平行執行可平行的任務

**Branch**: `009-sdd-drive-parallel-tasks` | **Date**: 2026-12-15 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/009-sdd-drive-parallel-tasks/spec.md`

## Summary

implement 子 session 把標 `[P]` 的任務分批交給多個 subagent 同時執行，每批的數量依 5 小時用量的剩餘比例決定，並留下每批的紀錄供回報。

做法：`sdd_drive.py` 新增兩個只給 implement 子 session 使用的指令。`batch-start` 以一次極小的 `claude -p` 查詢當下的用量、計算上限、
排除檔案衝突，回傳這一批要啟動的任務；`batch-end` 記錄結果並決定繼續或停止。子 session 以 Agent 工具啟動專用的 `sdd-task` subagent，
等整批結束後自己勾選與 commit。能由程式判定的規則（上限、衝突、模型不得更強、失敗後不再開始）都在腳本，可以測試。

主要的技術風險是執行中如何取得最新用量。實測中，子 session 的輸出只在開始時附上一次用量，不能依賴；另開極小的探測可以取得最新值（research E2、E3、D2）。

## Technical Context

**Language/Version**: Python 3.11+（uv 依 inline metadata 提供）；SKILL.md 與 README.md 為 Markdown

**Primary Dependencies**: Python 標準函式庫；相鄰的 `sdd_grill.py`（同 008）；`git`；`claude`（`-p`、`--agents`、stream-json 的 `rate_limit_event`）；
子 session 的 Agent 工具

**Storage**: 目標專案的 `.specify/sdd-drive/batches.json`（新增，不入庫）；`state.json` 的結構不變

**Testing**: `uv run --with pytest pytest`（pytest；既有的 CI `test` job 在 `ubuntu-latest` 與 `windows-latest` 執行）。
單元測試以真實的 git 與假的 `claude` 覆蓋；真實 subagent 的行為以 [quickstart.md](./quickstart.md) 人工驗收。不修改 CI

**Target Platform**: Linux 與 Windows 上的 Claude Code（實測版本 2.1.347，Linux）

**Project Type**: Claude Code skill（SKILL.md、README、一支腳本）

**Performance Goals**: `batch-start` 除探測外 1 秒內完成；探測實測約 1.6 秒，逾時 60 秒

**Constraints**:

- 不修改 Spec Kit 的檔案；plan 與 check 階段不變；一次一份 spec、同時一個流程的規則不變
- subagent 不勾選、不 commit；腳本不 commit、不 push
- 上限只看 5 小時用量；查不到時為 2；用量低不主動停止
- 既有專案的 `state.json` 必須仍可讀取
- 輸出與檔案不含絕對路徑與機密

**Scale/Scope**: 一份 spec 數個到數十個任務；單一使用者

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

依 constitution v1.0.2 檢查，Phase 0 前與 Phase 1 設計後結果相同。

| 原則 | 判定 | 說明 |
|---|---|---|
| I. 只包裝、不修改 Spec Kit | 通過 | 任務仍由 `speckit-tasks` 產生、由 `speckit-implement` 執行，只增加工作說明；新檔案在本 skill 自己的 `.specify/sdd-drive/` |
| II. Windows 與 Linux 完全對等 | 通過 | 查詢、計算、比對都在 Python；路徑不分大小寫比較，兩個平台結果相同；兩個平台的 CI 都測試；真實執行在 Windows 人工驗收（quickstart 8） |
| III. 保護既有檔案 | 通過 | 只寫自己的 `batches.json`，讀不懂時不覆寫；不在使用者或專案的 `.claude/agents/` 放檔案；失敗任務的變更以獨立 commit 保留，不捨棄 |
| IV. 先確認再寫入 | 通過（不適用） | 不產生或改寫 constitution 與 spec |
| V. 個人使用、repo 公開 | 通過 | 沒有新增設定；腳本的絕對路徑只經環境變數傳遞；檔案路徑寫入前掃描機密；探測只讀用量欄位 |
| VI. 文件語言 | 通過 | 設計文件與 README 為繁體中文；SKILL.md、工作說明、`sdd-task` 與訊息為英文 |

## Project Structure

### Documentation (this feature)

```text
specs/009-sdd-drive-parallel-tasks/
├── plan.md              # 本文件
├── research.md          # 實測 E1–E6、決策 D1–D12、取捨 T1–T6
├── data-model.md        # batches.json、上限、衝突的規則
├── quickstart.md        # 自動測試與人工驗收
├── contracts/
│   ├── cli.md           # batch-start、batch-end、探測、driver 與輸出的變更
│   └── skill.md         # 工作說明、sdd-task、SKILL.md、README 的變更
└── tasks.md             # /speckit-tasks 產生，不在本階段
```

### Source Code (repository root)

```text
home/skills/sdd-drive/
├── SKILL.md                         # 修改：回報批次
├── README.md                        # 修改：平行執行的說明
└── scripts/sdd_drive.py             # 修改：批次指令、探測、batches.json、工作說明、driver、輸出

tests/unit/
├── test_sdd_drive_batches.py        # 新增：上限、探測、批次指令、紀錄
├── test_sdd_drive.py                # 修改：工作說明、啟動參數、輸出欄位、clear
├── test_sdd_drive_skill.py          # 修改：SKILL.md 與 README 的內容
└── fixtures/sdd_drive/fake_claude.py  # 修改：回覆用量探測、在 implement 中呼叫批次指令

README.md                            # 修改：一句說明
```

**Structure Decision**：沿用 008 的單一腳本。批次指令需要它的鎖、紀錄驗證與 `claude` 啟動方式，拆成另一支腳本會重複這些程式，
而且 `test_sdd_drive_skill.py` 規定 skill 資料夾只有三個檔案。新測試放在新檔案，因為 `test_sdd_drive.py` 已超過 2600 行。

## 需求與驗證方式

| 需求 | 實現 | 驗證 |
|---|---|---|
| FR-001、SC-001 | 工作說明的批次流程（D1、D4） | 單元測試（工作說明、假的子 session 走完批次）；人工驗收 1 |
| FR-002 | 只改 implement 與 tasks 的工作說明；狀態判定不變 | 既有的 008 測試 |
| FR-003 | 工作說明；`not-parallel` | 單元測試；人工驗收 1 |
| FR-004、SC-003 | `file-conflict`（D5） | 單元測試；人工驗收 1 |
| FR-005 | `sdd-task` 的限制；`warnings`（D7） | 單元測試；人工驗收 3 |
| FR-006、SC-002 | `cap` 的計算與挑選（D3） | 單元測試（所有界限值） |
| FR-007 | 只讀 `five_hour` | 單元測試（7 天用量快用完時結果不變） |
| FR-008 | 每次 `batch-start` 重新探測；整批等待 | 單元測試（兩批之間用量改變） |
| FR-009 | `remaining_percent: null`、`cap: 2`；SKILL.md 註明 | 單元測試；內容檢查 |
| FR-010、SC-004 | `batch-stopped`、`next: stop`；工作說明第 3 點；008 的 `failed` | 單元測試；人工驗收 4 |
| FR-011、SC-005 | 只做未勾選的任務；`already-done` | 單元測試；人工驗收 5 |
| FR-012 | 關閉舊批次；先檢查檔案現況；008 的接續與自動接續 | 單元測試（失敗次數不變）；人工驗收 6 |
| FR-013、SC-007 | `model-too-strong`、`inherit`（D8） | 單元測試 |
| FR-014、SC-006 | `batches`、`unbatched`；SKILL.md | 單元測試；內容檢查；人工驗收 2 |
| FR-015 | tasks 的工作說明（D12） | 單元測試；人工驗收 7 |
| FR-016 | 不改 Spec Kit；plan 的工作說明不變 | 單元測試（plan 的工作說明與啟動參數不變） |

## 請特別注意的取捨

詳見 [research.md](./research.md)。

1. **整批等待（T1）**：一批要等最慢的任務做完才開始下一批。
2. **失敗任務的變更會 commit（D9）**：放在獨立、註明未完成的 commit；否則工作區不乾淨，修正後無法再次啟動。
3. **腳本決定名單，但不驗證子 session 真的照做（T3、D11）**：以 `unbatched`、`warnings` 與人工驗收發現偏差。
4. **用量欄位可能隨 Claude Code 版本改變（T5）**：改變時退化為最多 2 個並在回報註明。

## Complexity Tracking

沒有違反 constitution 的設計，不需要例外。
