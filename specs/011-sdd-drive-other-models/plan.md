# Implementation Plan: sdd-drive 可把 implement 交給 Claude 以外的模型

**Branch**: `011-sdd-drive-other-models` | **Date**: 2026-12-16 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/011-sdd-drive-other-models/spec.md`

## Summary

維護者照常輸入 `/sdd-drive`。主 session 判斷 implement 是機械性的工作時，以 `run --external` 啟動。
既有的 driver 依 `~/.claude/sdd-models.json` 的順序使用 `agy` 或 `copilot`，自己擔任協調者：讀 tasks.md、依 009 的規則分批、
為每個任務啟動一個外部行程、依檔案與 git 的狀態判定，再勾選與 commit。過程沒有 Claude 的 implement 子 session。

模型不能用就換下一個，最後由 Claude 接手；做失敗時停止整個流程，下一次由 Claude 修復。
能不能使用其他模型（排除、先前失敗、設定檔無效）由腳本決定，並在每一批啟動前重新檢查。

## Technical Context

**Language/Version**: Python 3.11+（由 uv 依腳本的 inline metadata 提供）；SKILL.md 與 README.md 為 Markdown

**Primary Dependencies**: Python 標準函式庫；以 `importlib` 載入相鄰的 `sdd_grill.py`，以及有設定檔時的 `sdd_models.py`；外部指令 `git`、`claude`，選用 `agy` 與 `copilot`

**Storage**: 讀取 `~/.claude/sdd-models.json`；專案的 `.specify/sdd-drive/`（不入庫），`state.json` 與 `batches.json` 升為 schema 2

**Testing**: `uv run --with pytest pytest`，由既有的 CI `test` job 在 `ubuntu-latest` 與 `windows-latest` 執行，不修改 CI

**Target Platform**: Linux 與 Windows 上的 Claude Code

**Project Type**: Claude Code skill（擴充既有的 SKILL.md、README 與腳本）

**Performance Goals**: 外部工具 10 分鐘沒有開始就終止，每個任務最多 60 分鐘；查詢用量最多 60 秒；`status` 增加的時間在 1 秒內

**Constraints**: 沒有設定檔時行為與 008、009 相同；不寫設定檔；被排除的專案不啟動其他模型；自動測試不使用網路與額度

**Scale/Scope**: 單一使用者、兩個工具、最多 10 個模型、一份 spec 數個到數十個任務

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

依 constitution v1.0.2 檢查，Phase 0 前與 Phase 1 後的結果相同：全部通過，沒有例外。

| 原則 | 說明 |
|---|---|
| I. 只包裝、不修改 Spec Kit | 不修改 Spec Kit 的範本、腳本與 skill，並列為受保護，被改就停止；對 tasks.md 只做勾選；新檔案只在本 skill 自己的資料夾 |
| II. Windows 與 Linux 完全對等 | 同一支腳本；提示避開 `cmd.exe` 的特殊字元；行程樹依平台終止；兩個平台的 CI 都執行測試。真實工具的行為由人工驗收涵蓋 |
| III. 保護既有檔案 | 不捨棄變更：未完成的工作放進獨立的 commit，違規的變更不還原，交給維護者；只還原本 skill 自己的紀錄與工具擅自做的勾選；舊紀錄自動升級 |
| IV. 先確認再寫入 | 不產生 constitution 與 spec |
| V. 個人使用、repo 公開 | 沒有新增可調選項；不把使用者的私人設定交給其他工具；輸出取代機密 |
| VI. 文件語言 | SKILL.md、腳本與工作說明為英文，README 與設計文件為繁體中文 |

## Project Structure

### Documentation (this feature)

```text
specs/011-sdd-drive-other-models/
├── plan.md
├── research.md          # 查證紀錄 E1–E11、決策 D1–D16
├── data-model.md        # 紀錄、狀態與換手的變更
├── quickstart.md        # 自動測試與人工驗收
├── contracts/
│   ├── cli.md           # sdd_drive.py 的變更
│   └── skill.md         # SKILL.md、README 與工作說明的變更
└── tasks.md             # 由 /speckit-tasks 產生
```

### Source Code (repository root)

```text
home/skills/sdd-drive/
├── SKILL.md                         # 選擇、宣布、換手、失敗與批次的回報
├── README.md
└── scripts/sdd_drive.py             # 設定檔、協調、判定、換手、schema 2
home/skills/sdd-models/
├── README.md                        # 移除「還不會使用這份設定」
└── scripts/sdd_models.py            # model_args 新增 prompt 參數

tests/unit/
├── test_sdd_drive_external.py       # 新增：本功能的腳本測試
├── test_sdd_drive.py                # 更新 schema 與輸出欄位
├── test_sdd_drive_batches.py        # 更新 schema 與輸出欄位
├── test_sdd_drive_skill.py          # 更新 SKILL.md 與 README 的檢查
├── test_sdd_models.py               # model_args 的預設行為不變
└── fixtures/sdd_drive/
    └── fake_worker.py               # 新增：假的 agy 與 copilot

README.md                            # 更新 /sdd-drive 與 /sdd-models 兩節
```

**Structure Decision**: 擴充既有的單一腳本，沿用它的鎖、紀錄、批次與檢查。拆成另一支腳本會重複這些程式，而且既有測試規定 skill 資料夾內恰好三個檔案（009 plan）。
新測試另放一個檔案，因為 `test_sdd_drive.py` 已有 2800 行。

## 需求與驗證方式

| 需求 | 實現 | 驗證 |
|---|---|---|
| FR-001、SC-001 | `--external` 只接受 implement（D1）；driver 協調（D2） | 單元測試（其他階段為 `usage`；成功時 Claude implement 為 0 次）；人工驗收 1 |
| FR-002、SC-003 | 換手在 driver 內（D12）；時限（D8） | 單元測試（一次 `run` 走完全部換手；停住的工具被終止） |
| FR-003 | SKILL.md 規則 8；`failed-before`（D12） | 內容檢查；單元測試 |
| FR-004 | 讀設定檔並依序使用（D14） | 單元測試（順序、找不到的工具） |
| FR-005、FR-006、SC-004 | `unavailable` 與換手（D7、D12） | 單元測試（D7 每一列；做到一半換手；已勾選的任務與失敗次數不變）；人工驗收 3 |
| FR-007、SC-005 | D7 的做失敗、D9 的違規；測試不通過時停止（008） | 單元測試（每個代碼；後面的 spec 沒有開始；沒有換手） |
| FR-008 | 修復規則（D12） | 單元測試（任務做失敗、測試不通過）；人工驗收 4 |
| FR-009、SC-002 | 每次啟動外部行程前檢查（D14） | 單元測試（排除、無法辨識、兩批之間才排除）；人工驗收 5 |
| FR-010 | 沒有設定檔時不載入 sdd-models | 既有的 008、009 測試；單元測試（缺少 sdd-models 仍可執行；工作說明不變）；人工驗收 6 |
| FR-011 | `models-invalid`（D14） | 單元測試（`invalid`、`conflict`、無法讀取；`claude` 啟動 0 次；執行途中變成無效）；人工驗收 7 |
| FR-012 | 工作說明、push 阻擋、擴大的保護範圍（D5、D10、D11） | 單元測試（push 失敗、改 spec、改寫歷史、改紀錄） |
| FR-013 | D7、D9；測試由腳本執行 | 單元測試（謊稱完成、沒有改變、自己勾選） |
| FR-014 | `external`（data-model） | 單元測試；內容檢查 |
| FR-015、SC-006 | `tool`、`model`、`reason`、`handover` | 單元測試（每筆都有值）；內容檢查 |
| FR-016、SC-007 | 挑選與檔案比對（D3、D4）；勾選與 commit 由 driver（D9） | 單元測試（標題界線、依序任務、相依、同檔案、檔案不明、`needs-files`；以時間重疊確認同時執行）；人工驗收 1 |
| FR-017 | `agy usage`、`batch_cap`（D6） | 單元測試（界限值、兩個 bucket、每種查不到、`copilot`、兩批之間改變、不呼叫 Claude 的探測） |
| FR-018 | 等整批結束、保留完成的任務（D9） | 單元測試（一個失敗、失敗與不能用同時發生）；人工驗收 4 |
| FR-019 | `batches.json` 與輸出的 `tool`、`code` | 單元測試；內容檢查；人工驗收 1、2 |
| FR-020 | 同一支腳本 | 兩個平台的 CI，含 Windows 的 `.cmd` |
| FR-021 | SKILL.md 與 README | 內容檢查 |
| 舊紀錄 | schema 1 自動升級（D13） | 單元測試（失敗次數、基準與批次保留；唯讀指令不寫回） |

## 風險與取捨

1. **沒有實際呼叫過其他模型**：工具在登入過期、額度用完時的表現，以及多個行程同時執行是否互相干擾，都未查證。猜錯時改用 Claude 或停止（D7）。實作後 MUST 做人工驗收 1 至 3。
2. **不是沙箱**：`agy` 沒有路徑限制，寫到專案以外的檔案不會被發現。push 有設定阻擋與事後檢查，但刻意繞過仍可能成功；阻擋是否生效尚未查證，由實作的自動測試驗證（D11）。
3. **平行時無法分辨是誰改的檔案**：共用一個資料夾，只能以整批檢查（D9）。有工具改到沒列出的檔案時，流程會停止；改到同一批其他任務的檔案則不會被發現。
4. **剩餘 80% 以上時不設上限**：依 FR-017 的表。`[P]` 任務很多時會同時啟動很多外部行程，負擔由機器承受。
5. **每個任務一個行程**：用掉較多其他工具的額度；commit 訊息由腳本產生，不一定符合專案的慣例（D2、D9）。
6. **換手前的部分成果沒有另外審查**：由之後的測試與 Claude 的對照檢查把關。
7. **維護者自行修好後仍會多一次 Claude implement**（D12）。

## Complexity Tracking

沒有違反 constitution 的設計。
