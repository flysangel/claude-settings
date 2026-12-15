# Quickstart: 驗證 sdd-drive 平行執行任務

介面見 [contracts/cli.md](./contracts/cli.md)、[contracts/skill.md](./contracts/skill.md)，資料見 [data-model.md](./data-model.md)。

## 前置

- 已安裝 uv、git 與 Claude Code，並以 claude.ai 訂閱帳號登入。
- 以 `tools/deploy.py` 把 `home/` 部署到 `~/.claude`。

## 自動測試（兩個平台的 CI 都執行）

```text
uv run --with pytest pytest tests/unit/test_sdd_drive_batches.py tests/unit/test_sdd_drive.py tests/unit/test_sdd_drive_skill.py
uv run --with pytest pytest
```

預期全部通過。假的 `claude` 會辨認用量探測並依設定回覆，不會連線。涵蓋：

- 剩餘 100、80、79、50、49、30、29、10、0 與各種查不到的情況，得到的 `cap` 符合 data-model 的表；7 天用量不影響結果。
- 每次 `batch-start` 都重新探測；挑選不超過上限；檔案衝突（含大小寫與上層目錄）不進同一批。
- 每一種 `reason` 與 `detail`；失敗後不能再開始；較早嘗試的批次關閉為 `interrupted`。
- `warnings`、`unbatched`、`batches` 出現在各指令的輸出；既有的 `state.json` 仍可讀取；`clear` 刪除 `batches.json`。
- 工作說明、`sdd-task` 與 SKILL.md 的必含事項；plan、tasks、check 的啟動參數不變。

## 人工驗收（真實的子 session，在暫存目錄的假專案進行）

準備：比照 008 的 [quickstart.md](../008-sdd-drive/quickstart.md) 建立假專案與一份很小的 spec，其 tasks.md 含 4 個改不同檔案的 `[P]` 任務、
2 個改同一檔案的 `[P]` 任務與 2 個依序任務。

| # | 步驟 | 預期 |
|---|---|---|
| 1 | 用量充足時輸入 `/sdd-drive` | `[P]` 任務同時執行；改同一檔案的兩個在不同批；依序任務不與其他任務同時進行；不需要額外輸入 |
| 2 | 看結束報告，並對照當時的 `/usage` | 每一批都列出任務、上限、剩餘用量、模型與結果；剩餘用量與 `/usage` 相符 |
| 3 | `git log --stat` | commit 都在 spec 的分支；沒有 subagent 建立的分支或 commit；`warnings` 為空 |
| 4 | 讓一個 `[P]` 任務必定失敗（例如要求讀取不存在的檔案）後執行 | 同批其他任務完成並勾選；沒有新任務開始；流程以失敗停止並列出兩者；未完成的變更在獨立的 commit |
| 5 | 修正後再次輸入 `/sdd-drive` | 只做未勾選的任務 |
| 6 | 批次執行中終止 driver 與子 session，再輸入兩次 `/sdd-drive`（第一次回報中斷，第二次接續） | 已勾選的不重做；失敗次數不變；舊批次沒有結果的任務為 `interrupted` |
| 7 | 以多個獨立檔案的 plan 執行 tasks 階段 | 對應的任務標 `[P]`；plan.md 沒有改變 |
| 8 | 在 Windows 重複 1 到 3 | 行為相同 |
