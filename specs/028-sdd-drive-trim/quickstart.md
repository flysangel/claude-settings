# Quickstart: 驗證 sdd-drive 精簡

## 前置需求

- `uv`、`git`，以及 Claude 或 agy。
- 手動情境一律在暫存的專案進行（以 `/sdd-init` 導入 Spec Kit），不使用有真正工作的專案。
- 手動情境需要新版的 skill。請維護者在方便時以 `tools/setup.sh` 或 `tools/setup.ps1` 部署，
  且當時沒有任何專案有未結束的步驟（[research.md](./research.md) R5）。實作的 agent 不對真正的家目錄部署。

## 自動測試

在專案根目錄：

```text
uv run --with pytest --with pytest-xdist pytest -n auto
```

預期全部通過，Linux 與 Windows 的 CI 也通過。只跑本功能相關的部分：

```text
uv run --with pytest --with pytest-xdist pytest -n auto tests/unit/test_sdd_drive.py tests/unit/test_sdd_drive_state.py tests/unit/test_sdd_drive_brief.py tests/unit/test_sdd_drive_checklists.py
```

另外確認：

```text
git grep -nE "keep-plan|plan-inputs|load_grill|baseline" -- claude/skills/sdd-drive orca
```

預期只剩 `sdd_drive.py` 中辨識並刪除舊檔 `plan-inputs.json` 的部分，以及讀取 schema 2 的部分。

## 情境 1：登記與驗收照舊（US1）

1. 在有一份小型 spec 的專案輸入 `/sdd-drive`。預期依 plan、tasks、implement、測試、check 完成，`status` 為 `done`。
2. 沒有把握的拒絕與驗收（不實的完成、改動受保護的檔案、第二個步驟、未做 check）由自動測試涵蓋。
3. 修改該 spec 的 `plan-input.md` 並 commit，再輸入 `/sdd-drive`。預期不因此停止。

## 情境 2：沿用舊紀錄

1. 取一份 schema 2 的 `state.json`，放進暫存專案的 `.specify/sdd-drive/`，執行 `status`。
   預期做過對照檢查的 spec 仍是 `done`，檔案內容沒有改變。
2. 原本是既有基準的 spec 預期為未完成，下一步是測試。

## 情境 3：自行決定的事項（US2）

1. 準備一份刻意留白的 spec，例如要求一個匯出指令，但不規定沒有資料時的行為與檔名。
2. 執行 `/sdd-drive` 到 implement 結束。預期 `specs/<name>/decisions.md` 存在，每項都有 [格式](./contracts/decisions.md) 規定的內容，
   `git log -- specs/<name>/decisions.md` 有 implement 期間的 commit，過程中沒有提問。
3. 中途停止執行者，放棄後再接續。預期先前的項目還在，新的項目接在後面。
4. 另以一份沒有空白的小 spec 執行。預期紀錄寫明沒有。

## 情境 4：結束的回報（US3）

1. 情境 3 結束時，預期回報以繁體中文依 A 到 D、E 與 F、G 的順序列出全部項目，G 類每項一行。
2. 兩份 spec 時，預期分開列出。
3. 預期遠端沒有新的 commit 或 PR。

## 情境 5：兩家與兩個平台

在 agy 重做情境 1 與 3，並在另一個平台重做一次。預期結果相同。
