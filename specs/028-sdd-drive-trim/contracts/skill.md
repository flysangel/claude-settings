# Contract: /sdd-drive 的規則

`claude/skills/sdd-drive/SKILL.md`（英文）與 `README.md`（繁體中文）。沒有提到的規則沿用現況。

## 移除

- `keep-plan` 與 `clear` 的指令、規則與階段；`plan-input`、`locked`（`next.action`）、`dependency` 各列；既有基準的說明。
- 選模型的理由、`hints`，以及把理由寫進回報。

## 修改

| 主題 | 規則 |
|---|---|
| 選模型 | 只留一張表：plan 與 check 用較強的模型；tasks 用一般的；implement 的機械性工作用一般的，新設計或先前失敗用較強的。不記錄 |
| git | 協調者不 commit、不 push，也不開 PR；全部完成後由維護者接手（FR-021） |
| `state-unreadable` | 指出欄位位置，說明後果，請維護者確認沒有步驟在執行後自行刪除 `.specify/sdd-drive/`。agent 不刪除 |
| 舊 spec | 第一次宣布時列出會被處理的 spec；不再有基準，沒有對照檢查紀錄的舊 spec 也在其中 |
| 實作失敗為 `requirements` | 不變：停止，由維護者修正 |

## 結束回報新增的一節

每次結束或停止時，對本次執行過 implement 的每份 spec，以及本次完成的 spec，讀取 `specs/<name>/decisions.md`：

1. 每份 spec 分開列出，使用繁體中文，不論維護者的其他語言設定（FR-020）。
2. 順序：A 到 D 類，再 E、F 類，最後 G 類。同類依編號。
3. A 到 F 類每項列出決定與檔案、文件的空白、比較過的做法、理由與類別；G 類每項一行。全部列出，不省略。
4. 檔案寫明沒有時，寫「沒有自行決定的事項」。
5. 檔案不存在時，寫明沒有紀錄、屬於異常，不替執行者補寫；不算步驟失敗。
6. 只轉述紀錄的內容，不判定對錯，也不因此停下來詢問。

## 兩家對等

Claude 與 agy 使用同一份規則，只有既有的 Agent differences 表不同。

## bot 一側的最小修改（`sdd-watch`）

- `supervise dispatch --step <id> --session <id> --model <model> --reason <text>`：後兩者改由 bot 傳入，事件欄位不變。
- `sdd-drive start` 的用法刪除 `--model`、`--reason`。
- `plan-input` 的行動、提問種類與紅線，以及 `keep-plan` 全部移除（`SKILL.md`、`README.md`、`SOUL.md`、`supervise.py`）。
  既有紀錄中這種提問仍可讀取。
- `dependency` 只表示缺少已部署的 `sdd-drive`。
