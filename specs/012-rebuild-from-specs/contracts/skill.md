# Contract: SKILL.md、README 與全域說明

## Frontmatter

`name: sdd-rebuild`、`argument-hint: "<old project path>"`、`disable-model-invocation: true`（只由維護者啟動，與現行相同）。
`description` 說明在新專案執行、以舊專案的 constitution 與 spec 為依據、舊專案只讀。

## 全程規則（SKILL.md 以英文寫出）

1. 不在舊專案建立、修改、刪除檔案，也不在其中執行任何指令，包括 git、建置與測試。
2. 只讀 `files` 列出的舊檔案，一次一個路徑；正規文件與 `masked` 的檔案只用 `show`；不對舊專案的資料夾做 Grep 或 Glob。
3. 不讀、不刪 `.sdd-export/` 與 `.sdd-rebuild/lineage.json`。
4. 確認前不呼叫任何 `speckit-*` skill，也不執行 `claim`、`focus`。
5. constitution 與 spec 只由 Spec Kit 產生；唯一的手動編輯是移除沒有依據的敘述，且只限這次產生的文件。
6. 使用 AskUserQuestion，一題一個決定，建議選項在最前並附理由；工具不能用時才以文字提問。
7. 機密值不出現在對話、進度與文件；只提檔案與行號。
8. 每個決定後以 `save` 存檔；不手動編輯進度檔或 `feature.json`。
9. 不納入全新需求：說明重建完成後以 `/sdd-grill` 處理。
10. 不自行 commit 或 push 產生的文件，除非維護者（或其全域指示）要求。
11. 未列出的 `reason` 或無法執行腳本時，回報錯誤與目前已寫入的內容，然後停止。

## 階段

| 階段 | 必要行為 | 需求 |
|---|---|---|
| 1 開始 | 先執行 `check`。沒有路徑時請維護者提供，不搜尋；給了多個路徑時說明只接受一個並請其選一個。有 `leftovers` 時提醒不再使用。處理每個 reason；有進度時接續 `next` | FR-001、FR-019、FR-020 |
| 2 判定來源 | 呈現 `documents` 與 `irregular`，請維護者確認哪些是正規文件、是否要從其他內容導出。要導出且過大時先縮小範圍 | FR-005、FR-010 |
| 3 讀取 | 先 `save` 取得快照，再以 `show` 讀正規文件。要導出時讀文件、設定、測試與程式結構，提出候選功能。需求只寫目前行為並附依據；疑點另列。沒有可提出的內容時說明並停止 | FR-002、FR-005–FR-009 |
| 4 新專案既有內容 | 已有 constitution 或 spec 時逐項呈現差異，由維護者決定對應、另外產生或捨棄；不改既有 spec | FR-017 |
| 5 逐項決定 | 先問全部保留或逐項檢視。疑點與待確認項目不論選哪個都逐項問。矛盾時引用兩邊並請維護者取捨 | FR-007、FR-011、FR-012、FR-021 |
| 6 摘要與確認 | 執行 `preview`，呈現保留、修改、合併、捨棄、疑點結論、來源與 spec 順序；確認後以 `confirmed` 存檔 | FR-013、FR-014 |
| 7 constitution | 只把確認的原則與治理規則交給 `speckit-constitution`；雙向比對，多出的規則移除或先問 | FR-004、FR-015 |
| 8 spec | 依順序一次一份：`show` 印出來源 → `speckit-specify` → `claim` → 雙向比對。不指定編號；舊編號的引用換成新的 spec 或功能名稱；舊 spec 中的技術細節不另外補充 | FR-004、FR-014、FR-016、FR-024 |
| 9 結束 | `focus` → 依其結果列出每份 spec 的位置與順序、未處理的新需求、沒有 constitution 時的建議 → `clear` → 說明下一步是 `/sdd-drive` 並停止 | FR-018、FR-023 |

每個階段都要列出所有結果與下一步。產生失敗時列出已產生與未產生的文件，不自行補寫，並說明再次執行會接續（FR-022）。
維護者中途停止時，確認進度已存並說明沒有產生文件。

## 產生的文件

繁體中文，規範詞保留英文；新專案既有文件使用其他語言時沿用該語言。不提世代，也不留下獨立的教訓文件。
從程式碼導出的需求不在 spec 中附舊專案的檔案路徑或程式碼；依據只用於確認過程。

## skill 的 README（繁體中文）

包含：用途、`/sdd-rebuild <舊專案路徑>` 的用法、前置需求（新專案已 `/sdd-init`、`uv`、同時部署 sdd-grill）、
舊專案不被寫入、沒有 spec 時會導出、進度位置與接續方式、下一步 `/sdd-drive`。

## repo 的 README 與 `home/CLAUDE.md`

- 兩者都不含 `sdd-export` 字樣；SDD skill 的數量為 5。
- README 刪除「從舊專案匯出養分」一節，「在新專案以養分重建」改為以舊專案的 constitution 與 spec 重建，並只說明一個指令。
- `home/CLAUDE.md` 的重生規則改為一條，維持「規則 + 預期」兩行格式：請維護者在新專案執行 `/sdd-rebuild <舊專案路徑>`；
  預期說明在新專案執行，且舊專案不會被寫入。該節仍是 5 條規則。
- 維護者機器上的 `~/.claude/` 不由本功能直接修改，重新部署後才更新。
