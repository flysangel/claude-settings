# sdd-rebuild

在新專案執行，以舊專案既有的 constitution 與 spec 為依據重建。你逐項保留、修改、合併或捨棄，確認摘要後，
由 Spec Kit 依相依順序在新專案產生 constitution 與 spec。舊專案從頭到尾只被讀取，不會被寫入。

## 用法

| 指令 | 作用 |
|---|---|
| `/sdd-rebuild <舊專案路徑>` | 在新專案重建；沒有給路徑時 Claude 會問你，不會自行搜尋 |

- 只能由維護者輸入 `/sdd-rebuild` 啟動（`disable-model-invocation: true`）。
- 只有這一個指令：不需要先在舊專案執行任何指令，舊專案也不必導入 Spec Kit。

## 前置需求

- 新專案已導入 Spec Kit（沒有時請先執行 `/sdd-init`）。
- `uv`：腳本 `scripts/sdd_rebuild.py` 一律以 `uv run` 執行，只用 Python 標準函式庫。
- 同時部署 `sdd-grill`：腳本載入它的 Spec Kit 狀態檢查與機密樣式。缺少時所有指令都會停止。

## 流程

1. 檢查新專案、舊專案的路徑，並列出舊專案的正規文件（`.specify/memory/constitution.md` 與各 `specs/<名稱>/spec.md`）。
2. 舊專案沒有 spec 或只有部分時，從文件、設定、測試與程式碼導出；每項需求附依據，疑點另列，過大時先縮小範圍。
3. 逐項決定保留、修改、合併或捨棄，一次一題並附建議；全新的需求不納入，重建完成後以 `/sdd-grill` 處理。
4. 確認摘要後，才經 `speckit-constitution` 與 `speckit-specify` 在新專案產生文件；確認前新專案的
   constitution 與 `specs/` 都不會改變。
5. 結束時列出每份 spec 的位置與順序；下一步是 `/sdd-drive`。

## 機密與舊專案

- 依檔名判定為機密的檔案（例如 `.env`、私鑰）不會被開啟；其他可讀檔案即使含疑似機密，仍可讀，只是疑似機密的行會被遮蔽，只告訴你檔案與行號。
- 舊專案的 `.sdd-export/` 與 `.sdd-rebuild/lineage.json` 不再使用，只會提醒你，不會讀取或刪除。

## 進度與接續

進度存在新專案的 `.specify/sdd-rebuild/`（不入庫，完成後清除）。中斷後再次執行 `/sdd-rebuild` 會從上次的位置接續，
已產生的 spec 不會重複產生。進度是由舊版寫入時會請你確認後清除並重新開始。
