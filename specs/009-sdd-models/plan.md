# Implementation Plan: sdd-models 選擇並測試 sdd-drive 可用的模型

**Branch**: `009-sdd-models` | **Date**: 2026-12-15 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/009-sdd-models/spec.md`

## Summary

維護者輸入 `/sdd-models`，挑選 `agy`、`copilot` 的模型並排序。腳本讓每個模型在暫存資料夾修改一個檔案並執行一個指令，
自己檢查結果，再把通過的寫入 `~/.claude/sdd-models.json`。`/sdd-models exclude` 與 `include` 管理只能用 Claude 的專案。

對話寫在 SKILL.md，其餘由 `sdd_models.py` 執行。測試與寫入是同一個指令，沒有通過的模型無法進入設定檔。
本 spec 不修改 `/sdd-drive`；它讀取設定檔屬於 spec 010。

## Technical Context

**Language/Version**: Python 3.11+（由 uv 依腳本的 inline metadata 提供）；SKILL.md 與 README.md 為 Markdown

**Primary Dependencies**: Python 標準函式庫；以 `importlib` 載入相鄰的 `sdd_grill.py` 取得機密樣式；外部指令 `uv`、`git`（專案是 git repo 時）、`agy` 與 `copilot`（選用）

**Storage**: `~/.claude/sdd-models.json`，每台機器一份

**Testing**: `uv run --with pytest pytest`，由既有的 CI `test` job 在 `ubuntu-latest` 與 `windows-latest` 執行，不修改 CI。測試以假的工具取代 `agy` 與 `copilot`

**Target Platform**: Linux 與 Windows 上的 Claude Code

**Project Type**: Claude Code skill（SKILL.md、README、一支腳本）

**Performance Goals**: 每個模型的測試最多 300 秒，一次最多 10 個；`exclude`、`include` 在一般專案約 1 秒內完成

**Constraints**: 不寫入專案、不讀取憑證、不安裝或登入工具；自動測試不使用網路與額度

**Scale/Scope**: 單一使用者、兩個可挑選的工具、數個模型、數十個排除項目

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

依 constitution v1.0.2 檢查，Phase 0 前與 Phase 1 後的結果相同：全部通過，沒有例外。

| 原則 | 說明 |
|---|---|
| I. 只包裝、不修改 Spec Kit | 不讀寫 `.specify/` 與 `speckit-*` |
| II. Windows 與 Linux 完全對等 | 同一支腳本；命令列提示避開 `cmd.exe` 的特殊字元（D5）；行程樹依平台終止（D8）；腳本測試在兩個平台的 CI 執行。真實工具的行為無法在 CI 測試，由人工驗收涵蓋 |
| III. 保護既有檔案 | 以歸屬標記辨識設定檔，衝突就停止；`reset` 只處理自己的檔案，需明確同意並先備份；重複執行結果相同 |
| IV. 先確認再寫入 | 不產生 constitution 與 spec；測試與取代模型清單前仍先確認 |
| V. 個人使用、repo 公開 | 只支援維護者的工具；專案路徑只存在使用者目錄；輸出取代機密；測試資料不含真實路徑與憑證 |
| VI. 文件語言 | SKILL.md 與腳本為英文，README 與設計文件為繁體中文 |

## Project Structure

### Documentation (this feature)

```text
specs/009-sdd-models/
├── plan.md
├── research.md          # 查證紀錄 E1–E9、決策 D1–D15
├── data-model.md        # 設定檔、狀態、測試結果
├── quickstart.md        # 自動測試與人工驗收
├── contracts/
│   ├── cli.md           # sdd_models.py 的介面
│   └── skill.md         # SKILL.md 的必要指示
└── tasks.md             # 由 /speckit-tasks 產生
```

### Source Code (repository root)

```text
home/skills/sdd-models/
├── SKILL.md
├── README.md
└── scripts/
    └── sdd_models.py

tests/unit/
├── test_sdd_models.py               # 腳本
├── test_sdd_models_skill.py         # SKILL.md 與 README 的內容
└── fixtures/sdd_models/
    └── fake_tool.py                 # 假的 agy 與 copilot，依情境成功、失敗或停住

README.md                            # 更新目前狀態，新增 /sdd-models 一節
```

**Structure Decision**: 與既有 skill 相同的單一資料夾。`main()` 接受使用者目錄、目前目錄、工具指令與時限，供測試替換，不另設環境變數。
`home/CLAUDE.md` 不變：它屬於 spec 002，且本 skill 只由維護者手動啟動。

## 需求與驗證方式

| 需求 | 實現 | 驗證 |
|---|---|---|
| FR-001 | `disable-model-invocation: true` | 內容檢查 |
| FR-002 | `check` 的 `tools` | 單元測試（找到、沒找到、清單解析失敗） |
| FR-003、FR-008 | `--model` 的先後即 `models` 的順序 | 單元測試；人工驗收 2 |
| FR-004、FR-005、SC-001、SC-004 | `apply` 測試、判定並寫入（D2、D6、D7） | 單元測試（每種 `code`；模型謊稱完成；部分通過） |
| FR-006、FR-010 | SKILL.md 流程 3、4 | 內容檢查（文字與順序）；人工驗收 1 |
| FR-007、SC-002 | `~/.claude/sdd-models.json` | 單元測試（專案資料夾不變；另一個專案讀到同一份） |
| FR-009 | `exclude`、`include`（D10、D11） | 單元測試（worktree、子目錄、搬移、clone、非 git、無關專案、無法辨識）；人工驗收 5、6 |
| FR-011、FR-012、SC-003 | 最後才寫入；重新讀取（D13） | 單元測試（全部失敗、測試中終止、測試期間變更排除）；人工驗收 3 |
| FR-013、SC-005 | 不讀憑證；取代輸出中的機密（D14） | 單元測試（輸出含假的機密）；內容檢查；人工驗收 4 |
| FR-014 | `claude` 不能挑選（D4） | 單元測試；內容檢查 |
| FR-015 | `conflict`、`invalid`、`reset`（D12） | 單元測試；人工驗收 7 |
| FR-016 | 同一支腳本 | 兩個平台的 CI，含 Windows 的 `.cmd` 與逾時終止行程樹 |
| FR-017 | SKILL.md 與 README | 內容檢查 |
| 沒有可用的工具 | `selectable_found` 為 0 | 單元測試；人工驗收 8 |

## 風險與取捨

1. **沒有實際呼叫過 `agy` 與 `copilot` 的模型**，因為這會用掉維護者的額度。啟動參數依說明文字決定，實作後 MUST 先做人工驗收 1，不符時只需修改工具表（D3）。
2. **測試時略過工具的核可**：`agy` 以 `--dangerously-skip-permissions` 執行，沒有路徑限制。工作內容由腳本產生且只涉及暫存資料夾，但這不是沙箱。
3. **`copilot` 的清單解析自說明文字**：格式改變時改為直接測試，不會擋住使用（D7）。
4. **排除偏向多擋**：同一歷史的 fork 與 clone 會一起被排除（D10）。

## Complexity Tracking

沒有違反 constitution 的設計。
