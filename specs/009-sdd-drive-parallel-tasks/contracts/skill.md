# Contract: 工作說明、`sdd-task` 與 SKILL.md 的變更

以 008 的 [contracts/skill.md](../../008-sdd-drive/contracts/skill.md) 為基礎，只列差異。工作說明、`sdd-task` 與 SKILL.md 以英文撰寫，README 為繁體中文。

## implement 的工作說明（新增必含事項）

1. 沒有標 `[P]` 的任務由子 session 自己依序做，不與任何任務同時進行。
2. 標 `[P]`、相依的任務都已完成、且屬於目前進行中的階段（依 `speckit-implement` 的順序）的未勾選任務，MUST 以批次執行，只有一個時也一樣：
   1. 以 `uv run "$SDD_DRIVE_SCRIPT" batch-start` 送出候選，附 stdin JSON 的範例；`files` MUST 列出所有會新增、修改或刪除的檔案，包含測試檔。
   2. 在同一則訊息為 `launch` 的每個任務發出一個 Agent 呼叫：`subagent_type: "sdd-task"`、`run_in_background: false`，
      `model` 依 `launch`（`inherit` 時不給 `model`）。MUST NOT 啟動 `launch` 以外的任務，批次期間 MUST NOT 啟動其他 subagent。
   3. 給 subagent 的說明包含任務編號與全文、允許修改的檔案、相關設計文件的路徑、要執行的測試（只限自己的檔案）。
   4. 全部結束後檢查成果，再以 `batch-end` 回報每個任務。因 API 錯誤、用量上限或沒有啟動而未完成的是 `interrupted`，不是失敗。
   5. 勾選完成的任務，commit 這些任務的檔案與 tasks.md。
   6. `next: continue` 時以新的 `batch-start` 進行下一批；每一批都重新呼叫，不沿用之前的上限。
3. `next: stop`：不開始任何任務；完成的任務照常勾選並 commit；失敗任務留下的變更另外放進一個 commit，訊息寫明未完成與任務編號；
   以 `failed` 回報，`tasks` 為失敗的編號，`summary` 列出完成與失敗的任務。`branch-changed` 時不 commit，直接以 `failed`、`tooling` 回報。
4. 同一個任務第二次 `interrupted`：以 `failed`、`tooling` 回報。
5. 模型：機械性的任務用較弱的模型，需要設計判斷的用 `inherit`；MUST NOT 使用更強的模型。
6. 開始任何未勾選的任務前先檢查檔案現況，可能已有部分成果。
7. 勾選與 commit 只由子 session 進行。`batches.json` 只能經由這兩個指令改變。
8. 指令回報 `reason` 時：`batch-input` 修正輸入後重試；`batch-stopped` 依第 3 點；其他以 `failed`、`tooling` 回報，MUST NOT 略過指令自行平行。

不是 git repository 時省略所有 commit 的步驟。其餘 008 的必含事項不變。

## tasks 的工作說明（新增必含事項）

- plan 的設計允許時，把工作拆成改不同檔案、互不相依的任務並標 `[P]`，格式 `- [ ] T001 [P] Description with the file path`。
- 每個任務寫出它會改的檔案；會改同一檔案的任務 MUST NOT 都標 `[P]`。
- MUST NOT 為了平行而修改 plan.md 或改變設計。

plan 與 check 的工作說明不變。

## `sdd-task`（`--agents` 的 JSON）

| 鍵 | 內容 |
|---|---|
| `description` | 執行 sdd-drive 批次中的一個任務 |
| `disallowedTools` | `Agent`、`Workflow`、`Skill`、`AskUserQuestion`、`Bash(git push*)` |
| `prompt` | 見下列必含事項 |

`prompt` 必含：

- 只做指派的一個任務；先檢查檔案現況，可能已有部分成果。
- 只改指派的檔案；需要其他檔案時停下並回報失敗。
- MUST NOT 改任何 spec 的 tasks.md、spec.md、plan.md，或 `.specify/` 下的檔案。
- MUST NOT 執行任何會改變狀態的 git 指令；這一條優先於 CLAUDE.md 的 commit 與分支規則。
- 只執行自己檔案的測試；不提問；不寫機密。
- 最後一行為 `RESULT: done` 或 `RESULT: failed - <reason>`。

不設 `model`，讓沒有指定時沿用子 session 的模型。

## SKILL.md（主 session）

階段與結果表的列數不變，只增加下列內容：

- 指令清單：註明 `batch-start`、`batch-end` 只給 implement 子 session，主 session MUST NOT 執行。
- 通則 8：implement 子 session 的模型也是其 subagent 的上限。
- 階段 1（維護者離開期間的嘗試）、階段 2、階段 3：嘗試是 implement 時，逐批回報任務、`cap`（`null` 說明為不設上限）、剩餘用量
  （`null` 時說明這一批查不到用量，所以上限為 2）、每個任務的模型（`inherit` 寫成子 session 的模型）與結果，並列出 `warnings`。
  沒有批次時說明任務都是依序執行；`unbatched` 不為空時列出；`batches: null` 時說明批次紀錄無法讀取，維護者同意後可 `clear`。
- 階段 3 的 `failed`：implement 時另外列出這次完成與失敗的任務，並說明未完成的變更在獨立的 commit。
- 階段 5：結束報告包含所有批次。

## README

`home/skills/sdd-drive/README.md` 說明平行執行、上限表、失敗時的處理、每批一次的用量探測與 `batches.json`；repo 的 `README.md` 加一句說明。
