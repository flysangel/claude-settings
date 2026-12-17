# Research: sdd-rebuild 以舊專案的 constitution 與 spec 重生

依據：spec.md、constitution 1.1.0，以及現行 `sdd_export.py`、`sdd_rebuild.py`、`sdd_grill.py`、`tools/deploy.py` 的程式碼。

## R1 舊 spec 如何成為依據而不被重寫成摘要（FR-002、FR-004）

- **Decision**: 保留的功能在進度中只記錄「來源文件的路徑 + 維護者決定的修改」，不記錄重寫過的需求。第一次 `save` 時，腳本把舊 constitution
  與各 spec.md 的文字（機密行已遮蔽）和雜湊存進進度的 `source`；Claude 之後一律以 `show` 讀這份快照，產生每份 spec 前再印一次，
  作為 `speckit-specify` 的輸入。`speckit-specify` 依範本重新產生，舊編號的引用換成新專案的 spec 或功能名稱。
- **Rationale**: 內容以舊文件為準，不經過一層會遺漏的摘要；快照讓確認的內容與產生時使用的內容相同，舊專案之後改動或無法存取也能接續。
  快照在不入庫的 `.specify/sdd-rebuild/`，完成後清除，不會變成另一份養分。
- **Alternatives considered**: 只存雜湊、產生時重讀舊專案（確認後舊文件若改動便無法完成）；沿用養分格式（FR-002 禁止）；
  複製舊檔再修改（FR-004 禁止，也繞過 Spec Kit）。

## R2 「正規的 constitution 與 spec」的判定（待確認項）

- **Decision**（工作假設，仍待維護者確認）: constitution 是 `.specify/memory/constitution.md`，spec 是 `specs/<資料夾>/spec.md`；
  必須是一般檔案、可解碼為 UTF-8、不是空白，且不是未填寫的範本（constitution 含 `[PROJECT_NAME]` 或 `[PRINCIPLE_1_NAME]`，
  spec 含 `[FEATURE NAME]`）。不要求舊專案有 `.specify/` 的其他檔案，也不檢查資料夾編號格式。
  不符合的檔案列在 `irregular`，附原因。SKILL.md 要求先把「哪些視為正規」呈現給維護者確認，再決定要不要導出。
- **Rationale**: spec 的 Assumptions 已給出定義（以 Spec Kit 慣例存放），足以實作；未確認的只是精確規則。判定集中在一個函式，
  每次執行又由維護者確認結果，日後調整規則只改一處。
- **Alternatives considered**: 停下來等確認（定義已足以設計，不構成需求不足）；接受任意位置的 spec 文件（無法可靠判定，
  它們仍可作為導出的依據）。

## R3 掃描程式放在哪裡

- **Decision**: 把 `sdd_export.py` 的唯讀掃描（排除規則、`Scan`、範圍檢查、大小門檻、機密檔名判定）移入 `sdd_rebuild.py`。
  機密樣式不再有副本，直接用相鄰 `sdd_grill.py` 的 `SECRET_PATTERNS`。驗證、匯出、世代與 README 產生的程式全部刪除。
- **Rationale**: 掃描只剩一個使用者；已經過兩平台測試的規則沿用風險最低。機密樣式的副本原本是為了讓 sdd-export 獨立執行，理由已消失。
- **Alternatives considered**: 新增共用模組資料夾（部署後會變成沒有 SKILL.md 的 skill 資料夾）；重寫掃描（無收益）。

## R4 如何確保舊專案零寫入（FR-003、FR-008）

- **Decision**: 腳本對舊專案只開檔讀取並執行 `git --no-optional-locks -c core.fsmonitor=false rev-parse|ls-files`。
  SKILL.md 禁止在舊專案執行任何指令（含 git），只准以 Read、Grep 開啟 `files` 列出的單一檔案，或用 `show`。
  新舊互為上下層目錄時也拒絕。測試在每個指令前後比對整棵舊專案（含 `.git/`）的內容與修改時間。
- **Rationale**: 一般的 `git status` 會改寫 index，fsmonitor 可能啟動常駐程式或執行設定的 hook。教訓與世代已移除，不再需要讀 git 歷史。
  新專案位於舊專案內時，寫入新專案就是在舊專案新增檔案，違反 FR-003；反向的情形一併拒絕，避免來源與產出混在一起。
- **Alternatives considered**: 保留舊的 git log 白名單（只為教訓服務）；先複製舊專案再讀（會把機密檔複製出去）。

## R5 機密（FR-009、SC-007）

- **Decision**: 機密檔以檔名判定，只列路徑、不開啟，`show` 也拒絕。可讀檔案含疑似機密的行時，`files` 標示 `masked: true`，
  只能用 `show` 讀取；`show` 把該行換成 `[line N withheld: looks like a secret]`，私鑰從 BEGIN 到 END 整段遮蔽。
  快照存遮蔽後的文字；`save` 拒收含疑似機密的內容，只回報欄位路徑。
- **Rationale**: 現行做法讓 Claude 開啟檔案再自律不複述，值已經進入對話。遮蔽後值從不進入對話。誤判只會少看到一行，並有標示。
- **Alternatives considered**: 整個檔案不讀（像 `token = next()` 這類誤判會讓大量程式碼無法讀）。
- **限制**: 樣式無法涵蓋所有機密，SKILL.md 仍保留「看到就不複述」的規則。

## R6 舊專案的 plan、tasks 與舊版流程的檔案（FR-016、FR-019）

- **Decision**: 有 spec.md 的 `specs/<資料夾>/` 內，其他檔案都歸為 `planning` 並排除。`.sdd-export/` 與 `.sdd-rebuild/` 一律排除；
  `check` 只以 `lstat` 判斷 `.sdd-export/` 與 `.sdd-rebuild/lineage.json` 是否存在並列在 `leftovers`，不列目錄、不開檔。
- **Rationale**: 讀不到就不會帶入。沒有 spec.md 的 `specs/`（例如 Ruby 的測試）不受影響。
- **Alternatives considered**: 允許讀 plan 當佐證（新流程不收集教訓，沒有用途）。

## R7 決定的表示與「不納入全新需求」（FR-011、FR-012、FR-021）

- **Decision**: 進度的 `items` 列出舊專案的每個原則、治理規則與功能，各有 `keep`、`modify`、`merge` 或 `drop`；`target` 的每個項目
  MUST 以 `from` 指出至少一個舊項目，不存在「新增」。`doubts` 存放疑似 bug、矛盾、改進建議與待確認項目，各有結論才能確認。
  拆分不是獨立的處置，以 `modify` 指向多個 `target` 表示。進度格式的 `schema` 升為 2。
- **Rationale**: 以資料結構排除全新需求，比只靠指示可靠；每份舊 spec 必須對應一個項目，使 SC-003 可由腳本檢查。
- **限制**: 腳本無法判斷「修改」是否其實是全新需求，由 SKILL.md 的規則處理：指出並轉到 `/sdd-grill`。
- **Alternatives considered**: 把教訓、新需求的階段留成可選（違反 FR-012、FR-018）。

## R8 中斷、失敗與重複執行（FR-022）

- **Decision**: 沿用 `.specify/sdd-rebuild/progress.json` 與自己的 `.gitignore`。`check` 由進度算出 `next`；每份 spec 產生後以 `claim`
  記錄資料夾，已記錄者不再產生；產生了但還沒記錄時，`next` 為 `claim` 而不是再次產生。最後 `focus`（內含驗證）、`clear`。
  舊版（schema 1）的進度回報 `progress-outdated`，經維護者同意才清除。
- **Rationale**: 狀態都在檔案中，與 005、007 一致；清除後再次執行時，已產生的 spec 就是新專案的既有內容，走差異流程（FR-017），不會重複產生。
- **Alternatives considered**: 轉換舊進度（內含世代與教訓，對應不明確，而且是短暫的本機檔案）；保留完成紀錄（違反 FR-018 的精神）。

## R9 移除 sdd-export 與部署（FR-025）

- **Decision**: 從 `home/skills/` 刪除資料夾，`tools/deploy.py` 不改。補一個部署測試，覆蓋「整個 skill 從來源消失」。
- **Rationale**: 部署清單中來源已不存在、內容未被修改的檔案會被刪除，空資料夾會被清除；使用者改過的檔案會以衝突回報並停止，符合原則 III。
  `deploy.py` 內沒有 skill 名稱，FR-025 所指「部署工具的說明」實際上只有 README 的說明文字。
- **Alternatives considered**: 留一個提示改用新指令的 sdd-export（違反 US4 與 SC-010）。

## R10 沒有原則可用時

- **Decision**: 舊專案沒有正規 constitution 時，從文件與設定導出原則，規則與功能相同（附依據、逐項確認）。最後仍沒有任何原則時，
  `constitution.action` 為 `none`，不產生 constitution，並說明之後以 `/sdd-grill` 建立。
- **Rationale**: 不捏造原則（原則 IV、FR-012）；spec 仍可完成重建。
- **Alternatives considered**: 停止重建（US2 的程式碼專案常沒有原則）；寫入通用原則（沒有依據）。

## R11 什麼算「不是專案」與「內容太少」（FR-010、FR-020）

- **Decision**: 路徑不存在、不是資料夾、或沒有任何可讀檔案時，由腳本回報 `old-missing`、`old-not-folder`、`old-empty`。
  有檔案但無法提出任何有依據的需求，由 Claude 判斷、說明並停止。過大的門檻沿用 1500 個檔案、10 MB 或兩個以上含套件資訊檔的區域；
  過大時只有要導出才需要縮小範圍，只用正規文件則不必。
- **Rationale**: 不要求 git 或特定檔案，任何語言的舊專案都能用；門檻已在 006 使用。
- **Alternatives considered**: 要求有 git 或套件資訊檔（會拒絕合理的舊專案）。

## R12 測試

- **Decision**: 測試指令為 `uv run --with pytest pytest`，CI 不變。移植掃描的測試，刪除匯出、世代與教訓的測試。對話行為以 SKILL.md
  的內容檢查加 quickstart 的人工驗收涵蓋。
- **Rationale**: 與其他 spec 一致；2026-12-15 在 Linux 執行現有測試為 2480 passed、9 skipped，可作為改寫前的基準。
- **Alternatives considered**: 在 CI 執行真正的 Claude 對話（需要憑證、費用且結果不固定）。

- 實作前基準（2026-12-15，Linux）：2480 passed、9 skipped。

## R13 不是有效 UTF-8 的名稱（T059、T063）

- **Decision**: 名稱不是有效 UTF-8 的 spec 資料夾列入 `irregular`（`encoding`）；`show` 的路徑與不可讀檔案相同，回報 `not-readable`；
  `--old` 與 `--scope` 回報 `usage`。輸出前統一把無法編碼的位元組寫成 `\udcXX` 文字；進度檔則用 JSON 跳脫，讀回時名稱不變。
  `save` 的輸入含無法編碼的文字時為 `invalid`。
- **Rationale**: 在單一輸出點處理，任何指令都不會因名稱而沒有 JSON；參數本身無法使用，不是舊專案不存在，所以 `--old` 用 `usage`，
  不用 `old-missing`。
- **Alternatives considered**: 每個指令各自處理（容易遺漏）；新增 reason（contract 已有的足夠）。
