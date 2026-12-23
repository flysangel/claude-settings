# Implementation Plan: sdd-rebuild 以舊專案的 constitution 與 spec 重生

**Branch**: `012-rebuild-from-specs` | **Date**: 2026-12-15 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/012-rebuild-from-specs/spec.md`

## Summary

把重生收斂成一個指令：在新專案執行 `/sdd-rebuild <舊專案路徑>`。舊專案的 constitution 與各 spec.md 本身就是養分；
沒有正規 spec 的功能在重建對話中從舊專案內容導出。維護者逐項保留、修改、合併或捨棄，確認摘要後由 `speckit-constitution`
與 `speckit-specify` 在新專案依相依順序重新產生。舊專案從頭到尾只被讀取；不再有養分檔、世代紀錄與獨立的教訓。

做法：維持「SKILL.md 負責對話與判斷、uv 腳本負責可機械判斷的事」的分工。改寫 `sdd_rebuild.py`：移除養分與世代紀錄，
把 `sdd_export.py` 中仍需要的唯讀掃描移入，新增 `files` 與 `show`；`sdd_grill.py` 仍作為相鄰模組提供 Spec Kit 狀態、
機密樣式與產生結果的驗證。`sdd-export` skill、它的測試與 fixture 整個移除，部署工具原有的清單機制會把它從機器上刪掉。

## Technical Context

**Language/Version**: Python 3.11+（由 uv 依腳本內的 inline metadata 提供）；SKILL.md 與 README.md 為 Markdown

**Primary Dependencies**: 執行期只用 Python 標準函式庫；以 `importlib` 載入相鄰的 `../sdd-grill/scripts/sdd_grill.py`；
外部指令只有腳本內唯讀的 `git rev-parse` 與 `git ls-files`（沒有 git 也能執行）；對話中呼叫 `speckit-constitution` 與 `speckit-specify`

**Storage**: 檔案，只在新專案：`.specify/sdd-rebuild/`（進度，不入庫，完成後清除）、`.specify/feature.json`（只改 `feature_directory`）；
constitution 與 spec 由 Spec Kit 寫入。舊專案沒有任何寫入

**Testing**: `uv run --with pytest pytest`。腳本以暫存目錄的真實檔案測試，Spec Kit 產生 spec 的部分以建立資料夾與 `feature.json` 模擬；
SKILL.md 與 README 以內容檢查測試；對話行為依 [quickstart.md](./quickstart.md) 人工驗收。CI 的 `test` job 在 Linux 與 Windows 執行同一指令

**Target Platform**: Linux 與 Windows 上的 Claude Code

**Project Type**: Claude Code skill（Markdown 指示 + 單一 Python CLI 腳本）

**Performance Goals**: 在可讀檔案 1500 個、10 MB 以內的舊專案，`check` 與 `files` 數秒內完成；機密掃描時間隨檔案大小線性成長

**Constraints**: 舊專案 0 寫入；確認前新專案的 constitution 與 spec 0 異動；機密值不進入腳本輸出與進度檔；不修改 Spec Kit 的檔案；
兩個平台的輸出相同（路徑一律以 `/` 分隔、UTF-8、LF）

**Scale/Scope**: 一位維護者；一次一個舊專案；典型的舊專案為 1 份 constitution 與 3–20 份 spec，或 1500 個檔案以內的程式碼

沒有未解的 NEEDS CLARIFICATION。spec 的 Assumptions 中「正規的 constitution 與 spec」的判定方式標為（待確認）：
本計畫採用 spec 已寫明的 Spec Kit 慣例位置作為**工作假設**，並在每次重建時把判定結果交給維護者確認
（[research.md](./research.md) R2）。它仍待維護者確認，不因為寫進本計畫而成為已確認的事實。

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 原則 | 設計如何符合 | Phase 0 前 | Phase 1 後 |
|---|---|---|---|
| I. 只包裝、不修改 Spec Kit | constitution 與 spec 只由 `speckit-*` skill 產生；唯一的後續編輯是移除沒有依據的敘述（FR-015）；自己的檔案只在 `.specify/sdd-rebuild/`；`feature.json` 只改 `feature_directory` | 通過 | 通過 |
| II. Windows 與 Linux 完全對等 | 單一 Python 腳本、同一測試指令、兩平台 CI；路徑比較在 Windows 不分大小寫 | 通過 | 通過 |
| III. 保護既有檔案 | 舊專案唯讀；新專案既有 constitution 與 spec 以指紋驗證未被改動；進度資料夾有不明檔案時停止；`sdd-export` 只刪除部署工具自己裝且未被修改的檔案 | 通過 | 通過 |
| IV. 先確認再寫入 | `claim`、`focus` 只接受已確認的進度；導出需求必附依據或標為待確認，待確認未決定時腳本拒絕確認 | 通過 | 通過 |
| V. 個人使用、repo 公開 | 不提供可調選項；含疑似機密的行由 `show` 遮蔽，進度檔拒收機密；測試用的假機密在執行時組成 | 通過 | 通過 |
| VI. 文件語言 | SKILL.md 與腳本為英文；skill 的 README 與本 spec 的文件為繁體中文 | 通過 | 通過 |
| VII. uv 與標準函式庫 | 腳本以 `uv run` 執行，`dependencies = []`；pytest 只用於測試 | 通過 | 通過 |

沒有違反事項，不需要 Complexity Tracking。

## Project Structure

### Documentation (this feature)

```text
specs/012-rebuild-from-specs/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── cli.md           # sdd_rebuild.py 的指令、輸出與 reason
│   └── skill.md         # SKILL.md、README 與全域說明必須滿足的內容
├── checklists/requirements.md
└── tasks.md             # 由 /speckit-tasks 產生
```

### Source Code (repository root)

```text
home/
├── CLAUDE.md                              # 修改：重生規則只剩 /sdd-rebuild
└── skills/
    ├── sdd-export/                        # 刪除整個資料夾
    ├── sdd-grill/scripts/sdd_grill.py     # 只改提到 sdd-export 副本的註解，行為不變
    └── sdd-rebuild/
        ├── SKILL.md                       # 改寫
        ├── README.md                      # 改寫
        └── scripts/sdd_rebuild.py         # 改寫；移入唯讀掃描

README.md                                  # 修改：移除匯出一節、改寫重建一節、skill 數量
tools/deploy.py                            # 不修改（R9）

tests/
├── conftest.py                            # 移除 export 與 lineage 的 helper，改寫 rebuild 的 helper
└── unit/
    ├── fixtures/sdd_export/               # 刪除
    ├── fixtures/sdd_rebuild/              # 刪除 lineage fixture
    ├── test_sdd_export.py                 # 刪除；掃描的測試移到 test_sdd_rebuild_scan.py
    ├── test_sdd_export_skill.py           # 刪除
    ├── test_sdd_rebuild_generations.py    # 刪除
    ├── test_sdd_rebuild_scan.py           # 新增：唯讀掃描、files、show、舊專案零異動
    ├── test_sdd_rebuild.py                # 改寫：進度、確認、claim、verify、focus、clear
    ├── test_sdd_rebuild_skill.py          # 改寫：SKILL.md 與 README 的內容檢查
    ├── test_sdd_secret_patterns.py        # 改寫：只剩 sdd-grill 的樣式，確認 sdd-rebuild 用的是同一份
    ├── test_claude_md.py                  # 5 個 SDD skill；不提到 sdd-export
    └── test_deploy.py                     # 新增：整個 skill 從來源移除後，機器上的資料夾也消失
```

**Structure Decision**: 沿用現有的「一個 skill 一個資料夾、一支腳本」結構，不新增共用模組（R3）。
CI 設定不變，因為 `test` job 已在兩個平台執行全部測試。

## 實作順序的限制

1. 先把掃描移入 `sdd_rebuild.py` 並改寫它，再刪除 `sdd-export`；現行腳本在執行時載入 `sdd_export.py`，順序相反會讓中間的 commit 無法測試。
2. 刪除 `sdd-export` 與更新 README、`home/CLAUDE.md`、`test_claude_md.py` 放在同一個 commit，因為測試會比對三者。
3. `specs/001`、`002`、`006`、`007` 不修改。
