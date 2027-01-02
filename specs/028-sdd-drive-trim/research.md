# Research: sdd-drive 精簡並記錄自行決定的事項

依據：[spec.md](./spec.md)、`.specify/memory/constitution.md`（2.0.0）、[plan-input.md](./plan-input.md)，以及規劃時的程式（`sdd_drive.py` 2438 行、`supervise.py` 2152 行）。

## plan-input 逐項對照

| 項目 | 與 constitution、spec 的比對 | 處理 |
|---|---|---|
| [not-a-constraint] `sdd_drive.py` 與 `supervise.py` 目前載入 `sdd_grill.py` 的 Spec Kit 狀態判定與機密樣式；sdd-grill 的程式移除前，需要的部分要先搬進 sdd-drive | 沒有衝突；`specs/029-sdd-grill-rules` FR-001 會刪除 `sdd_grill.py`，不先搬就會讓兩者停擺 | **採用**，範圍見 R1。讀取 `plan-input.md` 各項目的程式不搬，因為移除追蹤後沒有用途 |

## R1. 從 sdd_grill.py 搬來的部分

- **Decision**: `sdd_drive.py` 直接定義 `normalize_newlines`、`content_hash`、`git_head`、`SECRET_PATTERNS` 與 `looks_like_secret`、`spec_folders`、`spec_number`、`checklist_items`、`PLAN_INPUT_NAME`，
  刪除 `neighbour_path`、`load_grill`、`G()` 與 `dependency`。`supervise.py` 刪除 `grill()`，改由 `drive()` 取用；`drive()` 只在 `sdd_drive.py` 無法載入時回報 `dependency`。
- **Rationale**: 這是兩支程式實際用到的全部函式。搬過來後 `sdd-drive` 不再依賴另一個 skill。
- `sdd_grill.py` 的同名函式在 029 刪除前仍供 `sdd-grill` 與 `sdd-rebuild` 使用，不在本功能修改，所以會短暫重複。
  機密樣式的測試改為同時涵蓋 `sdd_drive.py`，避免這段期間兩份不一致。
- **Alternatives considered**: 抽成共用模組（只剩一個長期使用者，且多一個部署單位）；留給 029 搬（029 的範圍會擴大到 `sdd-drive`）。

## R2. 移除技術內容的套用追蹤（FR-007）

- **Decision**: 刪除 `plan-inputs.json`、`keep-plan`、`next.action: plan-input`、`status` 的 `plan_inputs`、`start` 與 `finish` 的 `plan_input`、快照的 `plan_items`。
  `plan-input.md` 仍是受保護的檔案。plan 的工作說明在該檔存在時加上「讀取並逐項處理」一節，程式只看檔案是否存在，不解析內容。
- **Rationale**: 內容由做 plan 的 agent 閱讀；格式錯誤或已修改都不阻擋（US1 情境 6）。
- **Alternatives considered**: 保留解析只為了擋下疑似機密的內容（`sdd-grill` 寫入前已檢查，而且這是程式本來就不負責判定的內容）。

## R3. 移除模型與理由的紀錄（FR-008）

- **Decision**: `start` 刪除 `--model`、`--reason`；紀錄與輸出刪除 `model`、`reason`；`status` 刪除只為選模型而算的 `hints`。步驟仍記錄 `agent`，因為工作說明的 skill 路徑與顯示佔用者需要它。
  主 session 選哪個模型是 `SKILL.md` 的規則：一張步驟對模型的表，不寫理由。
- bot 一側：`supervise dispatch` 目前從 `open_step` 抄 `model` 與 `reason`。改為由 bot 以 `--model`、`--reason` 傳入，事件格式不變，
  既有的 bot 紀錄仍可讀取，`specs/022-bot-supervision` 的行為不變。是否也精簡由 030 決定。
- **Alternatives considered**: 從 bot 的紀錄一併刪除（屬於 030 的範圍，會改變 022 的行為）；接受舊參數但忽略（留下沒有作用的介面）。

## R4. 移除既有基準（FR-009）

- **Decision**: 刪除 `baseline`、`baseline_reset` 與相關判斷。所有 spec 都要任務全部勾選、測試通過，且以目前的 `tasks.md` 做過 `converged` 的對照檢查才是 `done`。
- **影響，維護者需要知道**: 沒有對照檢查紀錄的舊 spec 會變成未完成，並排在新 spec 之前。本專案有 20 份（001 到 022），
  部署後在沒有它們紀錄的專案目錄執行時，下一步會是 `001-deploy-tool` 的測試。同一個測試指令一次可涵蓋連續的多份，但對照檢查每份一次；
  被後來的 spec 取代的舊 spec 很可能被找出「漏做」而停止。這是 FR-009 與 Edge Cases 明文規定的結果，本 plan 照做，不另設例外。
  維護者部署前可以自行決定如何處置已作廢的舊 spec（例如移出 `specs/`），這不在本功能的範圍。
- **Alternatives considered**: 轉換紀錄時把舊基準當成已檢查（等於保留特殊認定，也違反 FR-006）；讓維護者指定略過的 spec（spec 沒有要求的新功能）。

## R5. 紀錄的格式與轉換

- **Decision**: `state.json` 升為 schema 3（[data-model.md](./data-model.md) 第 1 節）。讀到 schema 2 時在記憶體中去掉被移除的欄位，下一次寫入才存成 schema 3，並刪除 `plan-inputs.json`。
  刪除 schema 1 的轉換、`next.action: locked` 與舊版檔名；schema 1 一律是 `state-unreadable`。
- **Rationale**: schema 2 是目前部署的版本，不轉換就會讓做過的 spec（含本專案的 026、027）重新測試與檢查。schema 1 是 019 之前的格式，已沒有必要維護兩代轉換。
- 轉換時若有未結束的步驟，它仍是未結束；舊的快照格式不同，`finish` 回報 `snapshot-unreadable`，只能放棄後重做。部署應在沒有未結束步驟時進行（bot 原本就在合併後才更新）。
- **Alternatives considered**: 不轉換（重做已完成的工作）；不升版號（兩種欄位無法分辨）。

## R6. 移除 clear

- **Decision**: 刪除 `clear`。`state-unreadable` 時說明後果，請維護者確認沒有步驟在執行後自行刪除 `.specify/sdd-drive/`，再重新輸入 `/sdd-drive`。
- **Rationale**: FR-001 列出的保留功能沒有它。它原本存在是因為手動刪除會重新認定既有基準；基準移除後，刪除資料夾與 `clear` 的效果相同：每份 spec 再測試與檢查一次。
  它不符合原則 IX 的任何一項，所以不保留程式。
- **Alternatives considered**: 由 agent 刪除（它無法得知是否還有執行者在工作）。

## R7. 自行決定的事項放在哪裡、長什麼樣

- **Decision**: `specs/<name>/decisions.md`，一份 spec 一個 Markdown 檔，依記下的順序往後加，每項標題帶編號與類別，格式見 [contracts/decisions.md](./contracts/decisions.md)。內容用繁體中文。
- **Rationale**: 依序附加可讓中斷後接續不必重排（Edge Cases）；類別寫在標題，結束時的排序由回報的人做。維護者可直接閱讀，030 的 bot 也讀得到。
- **Alternatives considered**: 依類別分節（附加時要插入中間，平行任務容易衝突）；JSON（需要程式，維護者難讀）；寫進 `tasks.md`（會改變 `tasks_hash`，測試與檢查紀錄全部失效）。

## R8. 由誰記、怎麼要求

- **Decision**: 只在 implement 的工作說明加一節（FR-010 到 FR-018 的規則、七個類別、格式）。平行任務的 subagent 不寫這個檔，在回報中附上規定的內容，由 implement 執行者在接受該任務時記入，並與任務同一個 commit。
  該節明寫優先於工作說明中「把技術決定的理由寫進 spec 文件」的通則，避免記兩次。plan 的工作說明不變（FR-019）。
- **Rationale**: 工作說明是 Claude、agy 與 bot 的 worker 共同的入口。單一寫入者避免平行寫入同一個檔案。
- **Alternatives considered**: 修改 `speckit-implement`（違反原則 I）；寫在全域 `CLAUDE.md`（bot 的 worker 與其他工作也會受影響，且不含步驟資訊）。

## R9. 驗收不檢查這份紀錄

- **Decision**: 不新增 `problems` 代碼。沒有提交時由既有的 `uncommitted` 判為失敗，滿足 FR-012。檔案不存在時不判失敗，`/sdd-drive` 的結束回報寫明「沒有紀錄，屬於異常」。
- `decisions.md` 不是受保護的檔案；check 步驟改動它時也不算 `check-touched-files`（Edge Cases 最後一項）：比對檔案時排除本 spec 的這個檔；
  「沒有漏做卻多了 commit」只在這個檔沒有變動時才判為問題。未提交時仍是 `uncommitted`。
- **Rationale**: spec 的 Assumptions 明定它不是驗收的依據；030 也把「沒有紀錄」當成可能出現並由 bot 處理的情況。
- **Alternatives considered**: 檔案不存在就判為失敗（把給人的資訊變成驗收條件，執行者為了通過會補寫）。

## R10. 結束時的回報與不推送

- **Decision**: 都是 `SKILL.md` 的規則。結束或停止時讀取本次處理過的每份 spec 的 `decisions.md`，每份分開，依 A 到 D、E 與 F、G 排序，G 每項一行。通則明寫不 push、也不開 PR。
- 驗收仍有 `pushed` 檢查，執行者的推送會被判為失敗。
- **Alternatives considered**: 由程式產生清單（不符合原則 IX 的任何一項）。

## R11. 保留的程式與原則 IX

符合的條件：**甲** 做錯了無法復原或會影響外部；**乙** 結論不能依賴執行者自己的說法；**丙** 必須在不喚醒模型的情況下執行。

| 程式 | 條件 | 理由 |
|---|---|---|
| `status` 的判定、下一步 | 乙、丙 | 是否完成由檔案與紀錄判定；bot 的背景巡檢 `check.py` 在不喚醒模型時呼叫它 |
| `start`：快照、鎖、單一步驟、乾淨工作區、分支 | 甲、乙 | 驗收需要開始時的快照；在錯的分支或別人的變更上開始會混入別人的工作 |
| `start`：checklist 未完成時拒絕 | 乙 | 是否審查完不能由執行者認定；沿用 015 |
| `start`：工作說明 | 乙 | 三種執行者收到相同的規則，協調者不能省略或改寫 |
| `finish`、`abandon`：驗收與結果 | 乙 | 檔案、git 與快照的比對 |
| `test`：執行測試並記錄 | 乙 | FR-003 |
| `holder`（`test-run.json`） | 丙 | `check.py` 依它判斷測試是否卡住 |
| 機密樣式 | 甲 | 紀錄與輸出會進入對話與 PR，洩漏後無法復原 |
| 讀取 schema 2 | 乙 | 保住既有的驗收結果；手動改紀錄等於採信說法 |

其餘在 FR-007 到 FR-009、R1 與 R6 移除。剩下的程式只刪不重寫，降低驗收變弱的風險。

## R12. 測試

- **Decision**: 刪除檢查用詞的 `test_sdd_drive_skill.py`，並從 `test_sdd_skills_agents.py` 的用詞檢查移除 `sdd-drive`（原則 II）；刪除 `test_sdd_drive_plan_input.py`。
  其他測試跟著介面修改。工作說明是程式的輸出，仍測試它依步驟、git、檔案是否存在而含有或不含哪一節，不逐字比對規則。
- 新增：schema 2 的轉換與寫入、沒有基準、`decisions.md` 在 check 被改動、只有 implement 的工作說明含紀錄的規則、受保護檔案與 FR-004 到 FR-006 仍然成立。
- bot 的測試：移除 `plan-input` 的行動與紅線、`keep-plan`；`dispatch` 帶入模型與理由；缺少 `sdd-grill` 不再是 `dependency`。
- 執行方式沿用 027：`uv run --with pytest --with pytest-xdist pytest -n auto`（規劃時 2638 項，約 80 秒），兩個平台的 CI 執行同一套。

## R13. bot 一側只做必要的修改

- **Decision**: 只改會因本功能而停擺或失效的部分：`grill()`、`dispatch`、`plan-input` 的行動與紅線，以及 `sdd-watch` 與 `SOUL.md` 對應的文字。列出自行決定的事項、依類別決定合併等，全部留給 030。
- **Rationale**: `specs/030-bot-supervision-trim` FR-020 規定它處理 bot 一側；但合併後 bot 就會使用新的 `sdd_drive.py`，所以介面必須同時相容。

## R14. 實作時的決定

- `git_head` 搬入後改經 `run_cmd` 執行：既有測試規定 `sdd_drive.py` 的所有程序都經過它。指令與回傳值不變。
- `plan-input.md` 是 symlink 或資料夾時不算一般檔案，plan 的工作說明不加 `## Input for the plan`；沿用原本「不是一般檔案就不使用」的認定。
- `supervise dispatch` 的 `--model`、`--reason` 都是必填：事件欄位不變，漏給會讓紀錄少掉模型與理由。
- 維護者自己在 `main` 完成的 spec，bot 現在會先測試、再做對照檢查，接著 `sync` 回 `main`，才算已合併。這是移除既有基準（R4）的結果，流程不需要新的程式。
- `specs/022-bot-supervision/contracts/cli.md` 仍列有 `plan-input` 行動。其他 spec 的文件不修改，所以「每個行動都有測試」的測試排除它，並註明由本功能移除。
