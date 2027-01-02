# sdd-drive

spec 確認之後，依編號一份一份地把每份 spec 做完：plan、tasks、implement，接著執行測試，最後以 Spec Kit 的
對照檢查（`speckit-converge`）確認沒有漏做，才開始下一份。過程不等你核可，只在需要你處理時停止並回報。

## 定位

`sdd-drive` 只做四件事：判定下一步、登記步驟、驗收、執行測試。它不啟動模型。

步驟的執行者可以是 Claude 的 subagent、agy 的 subagent，或 Orca bot 派出的 worker。三者使用同一套介面，
以相同的標準驗收。`/sdd-drive` 在 Claude 與 agy 都能使用（`tools/deploy.py` 在 `PATH` 上有 `agy` 時也部署到 agy），
由哪一家執行就只派哪一家自己的 subagent，不啟動另一家。兩家共用同一份紀錄，停止後可以換另一家接續。

## 用法

| 指令 | 作用 |
|---|---|
| `/sdd-drive` | 從第一份未完成的 spec 的下一個步驟開始，依序做到全部完成或停止 |

- 兩家的指令相同，沒有參數；只由維護者在主 session 啟動。
- Claude 以 `disable-model-invocation: true` 保證不會主動使用。agy 沒有這種設定，只能靠 skill 內的規則
  （維護者沒有要求時先詢問，同意前不執行指令），保證程度較低。
- 主 session 只協調：執行腳本、派 subagent、回報，不親自做任何步驟。沒有 subagent 可用時回報並停止。

腳本 `scripts/sdd_drive.py` 的指令（一般不需要你自己執行）：

| 指令 | 作用 |
|---|---|
| `status` | 唯讀查詢各 spec 的進度、下一步與佔用者（`holder`） |
| `start` | 登記一個步驟、切換到該 spec 的分支並寫出工作說明 |
| `finish` | 驗收未結束的步驟並記錄結果 |
| `abandon` | 放棄未結束的步驟，保留所有變更 |
| `test --spec <dir> --agent claude\|agy` | 親自執行該 spec 的測試並記錄結果 |

## 前置需求

- 專案已導入 Spec Kit（`/sdd-init`），且有 `speckit-plan`、`speckit-tasks`、`speckit-implement`、
  `speckit-converge` 四個 skill。Claude 與 agy 兩家至少一家完整，且執行步驟的那一家必須完整；缺少時執行 `/sdd-update`。
- 已有 spec（`/sdd-grill` 或 `/sdd-rebuild` 產生）。
- `uv` 與 `git`。腳本以 `uv run` 執行，只用 Python 標準函式庫。

## 什麼算「完成」

- 任務全部勾選、測試通過，而且對照檢查沒有找到漏做。plan 或 tasks 若只是未填寫的範本，不算已產生。
- 驗收只看檔案、git 與步驟開始時的快照，不採信執行者的說法。測試指令取自該 spec 的 plan.md 的
  `**Testing**:` 行，由腳本親自執行。
- 完成的定義對所有 spec 相同。部署本版後，沒有對照檢查紀錄的舊 spec 會變成未完成並排在前面；
  第一次宣布時會列出將處理的 spec。

## 技術內容

整個專案的限制寫在 constitution；單一功能的限制與非限制寫在 `specs/<name>/plan-input.md`（由 `/sdd-grill` 或
`/sdd-rebuild` 產生，可以直接修改，不得含密碼、金鑰、權杖等機密值）。格式如下：

```markdown
# Plan input

- [constraint] 只使用標準函式庫
- [not-a-constraint] 偏好單一執行檔
```

一行一項，以 `[constraint]` 或 `[not-a-constraint]` 開頭；縮排兩個以上空白的下一行接續該項。
可以有空白行、`#` 標題與 `<!-- -->` 註解。腳本不檢查格式，也不因此停止；有無法判讀的內容時由 plan 的執行者處理。

- 每個 plan 執行者收到該檔的全部項目：`[constraint]` 必須遵守，`[not-a-constraint]` 只供參考，並在 research.md
  逐項寫下如何處理。任何執行者都不得修改這個檔案。
- 限制做不到或互相衝突（含與 constitution、spec 衝突）時不改用其他作法：以失敗停止，寫出是哪一項與原因。
- 沒有這個檔案的 spec，行為不變。

plan 之後修改 `plan-input.md` 不追蹤也不阻擋；要重做 plan，由你刪除該 spec 的 `plan.md` 與 `tasks.md`（若有）並 commit。

## 實作前的 checklist

`specs/<name>/checklists/` 內的 checklist 由你審查。開始實作前只要有未勾選的項目（或檔案無法讀取），`/sdd-drive`
就會停止，列出每個 checklist 與未完成數量。這不算失敗，不增加失敗次數，也不會替你勾選。兩個選擇：

1. **審完**：勾選全部項目、commit，再輸入 `/sdd-drive`。
2. **仍要繼續**：看過清單後明確告訴主 session，它就開始實作。
   實作結束前不要修改 checklist，否則這次實作會被計為失敗。

- 仍要繼續**只有一次有效**：只適用這份 spec 的這一次 `/sdd-drive`；之後再輸入 `/sdd-drive` 而要進入實作時
  （包括中斷後接續與補做漏做的項目），仍有未勾選的項目就會再停止一次。
- 執行者不得修改任何 checklist；被改動時以失敗停止並列出檔案。
- 沒有 checklist 或已全部勾選的 spec，行為不變。

## 會在什麼情況停止

- 開始實作前 checklist 有未勾選的項目：見[上一節](#實作前的-checklist)，不算失敗。
- 步驟失敗：執行者回報失敗。需求有矛盾時，執行者不修改 spec 或 constitution，而是回報失敗，由你修正。
- 驗收不符：一次列出全部問題，例如任務沒有勾完、改動了受保護的檔案、換了分支、執行期間有 push、結束時有未提交的變更。
- 對照檢查找到漏做（包括多做的工作）：漏做的項目附加為 tasks.md 的未勾選任務並逐項列出，不自動修正。
- 測試不通過。
- 工作區有未提交的變更：請你先提交或處理，本 skill 不捨棄、不 stash、也不替你 commit。
- 有未結束的步驟：見下一節。

停止時不跳過，也不開始後面的步驟或 spec。

## 未結束的步驟與放棄

已開始、未結束的步驟一直佔用專案：沒有時間限制，也不偵測執行者是否仍在執行。

### 顯示佔用者

- 未結束的步驟：`status` 的 `open_step` 顯示由哪一家登記。另一家登記的步驟處理方式相同，不會替它完成，
  只有你明確表示後才放棄。
- 正在執行測試：`status` 的 `holder` 顯示由哪一家、從何時、在測試哪份 spec；無法得知時為 `null`。
  `/sdd-drive` 會再查詢一次，仍被佔用就停止並說明，不做任何變更。

- 再輸入 `/sdd-drive` 時，會顯示這個步驟由誰、何時開始，並詢問你要放棄並接續，或維持佔用。
- 放棄不算失敗，變更保留在原處。放棄前請先確認執行者已停止，腳本無法替你確認。
- 執行者遇到用量上限或 API 錯誤時，步驟維持未結束，不會自動接續。

## 如何接續

再輸入一次 `/sdd-drive`。進度依專案內的檔案與紀錄重新判定：

- 沒通過驗收或被放棄的步驟，重做同一步驟；執行者先檢查現有檔案，從未完成處接著做。
- 已勾選的任務與已完成的 spec 不重做。
- 對照檢查找到的漏做先補做，再重新測試與檢查。

## implement 的平行執行

標 `[P]`、相依已完成且不改同一檔案的任務，由執行 implement 的 agent 分派給自己的 subagent，同時最多 5 個；
其他任務依序執行。不能分派時全部依序執行，不算失敗。

- 上限由執行者遵守，腳本無法得知實際同時執行了幾個。
- subagent 只做一個任務、只改指派的檔案；勾選 tasks.md 與 commit 由執行者進行。
- subagent 的模型不會比執行者更強。
- 有任務失敗時，等執行中的任務結束、提交完成的部分、不再開始新任務，並回報失敗。

## 自行決定的事項

執行 implement 的 agent 遇到 spec、plan、tasks 與 constitution 都沒有規定、換一個人做可能選不一樣的地方時，
當下記入 `specs/<name>/decisions.md`（決定、檔案、文件的空白、比較過的做法、理由），隨任務提交，不停下來詢問。

| 類別 | 範圍 |
|---|---|
| A | 對需求的解讀 |
| B | 對外的介面 |
| C | 保存下來的資料 |
| D | 機密與權限 |
| E | 預設值與錯誤處理 |
| F | 測試的取捨 |
| G | 內部結構 |

- 它給你閱讀，不是驗收依據。對照檢查步驟改動它不算失敗，但有未提交的變更仍是失敗。
- `/sdd-drive` 結束或停止時，對本次執行過 implement 或本次完成的每份 spec，依 A-D、E-F、G 的順序以繁體中文全部列出。
- 沒有這個檔案時寫明沒有紀錄、屬於異常；不補寫，也不算步驟失敗。

## 權限確認

依執行本 skill 那一家的權限設定（Claude 的 subagent 沿用主 session 的設定）；跳出確認時需要你回應，否則流程停在那裡。

## git 與 push

- 每份 spec 在名稱等於其資料夾名稱的分支上進行；分支不存在時從目前的 HEAD 建立，所以後一份疊在前一份之上。
  分支已存在且分岔時停止，不合併、不重設。
- commit 由執行者進行；本 skill 與主 session 都不 commit、不 push、不開 PR。
- 步驟執行期間的 push 會判為失敗。全部完成後由維護者接手：push，並確認兩個平台的 CI 與 tasks.md 的 Notes 中需要你親自做的項目。

## 模型的選擇

每次登記步驟前，主 session 依步驟與該 spec 的規模選模型，不記錄。不一律使用最強的模型。預設如下：

| 步驟 | Claude | agy |
|---|---|---|
| plan、對照檢查 | `opus` | `pro` |
| tasks | `sonnet` | `flash` |
| implement：機械性的修改 | `sonnet` | `flash` |
| implement：需要新設計或先前失敗 | `opus` | `pro` |

## 紀錄

位置是專案的 `.specify/sdd-drive/`，不入庫：

| 檔案 | 用途 |
|---|---|
| `state.json` | 每個步驟的執行者與結果、測試紀錄（schema 3） |
| `open-step.json` | 未結束步驟開始時的快照，供驗收使用 |
| `test-run.json` | 測試執行期間記下由哪一家、哪份 spec、何時開始，供顯示佔用者 |
| `brief.md` | 未結束步驟的工作說明 |
| `lock` | 單一指令執行期間的鎖 |
| `.gitignore` | 固定內容，讓整個資料夾不入庫 |

- `open-step.json` 與 `brief.md` 在步驟結束或放棄時刪除；`test-run.json` 在測試結束時刪除。
- 紀錄無法讀取（`state-unreadable`）時，腳本指出欄位位置，不改動任何檔案。確認沒有步驟在執行後，
  由你自行刪除 `.specify/sdd-drive/`；每份 spec 會再測試與對照檢查一次。agent 不會替你刪除。
- 本 skill 不讀取、不修改 `.specify/sdd-drive-state.json`（另一個工具的檔案）與 `.specify/.gitignore`。

## 從舊版沿用

- schema 2 的紀錄讀取時自動轉換；第一次寫入時存成 schema 3，並刪除不再使用的 `plan-inputs.json`。
- 轉換時未結束的步驟仍未結束，但快照格式不同、無法驗收，只能放棄後重做。
- schema 1 的紀錄一律無法讀取（`state-unreadable`）。資料夾內有 schema 1 的檔案（`cancel`、`batches.json`、
  `plan-handover.json`）時是 `conflict`，不讀取也不寫入。
- 移除的功能：自行啟動子 session、背景等待、用量上限後自動接續、依用量決定平行數量與逐批紀錄。
