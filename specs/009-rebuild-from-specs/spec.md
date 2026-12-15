# Feature Specification: sdd-rebuild 以舊專案的 constitution 與 spec 重生

**Feature Branch**: `009-rebuild-from-specs`

**Created**: 2026-12-15

**Status**: Draft

**Input**: User description: "sdd-rebuild 以舊專案的 constitution 與 spec 重生（併入並取代 sdd-export）：養分就是舊專案的 constitution 與 spec 本身；只保留在新專案執行的 /sdd-rebuild <舊專案路徑>；舊專案完全不寫入；舊專案沒有正規 spec 時在重建過程中導出；移除世代紀錄與獨立的經驗教訓。"

## User Scenarios & Testing *(mandatory)*

本功能修訂 006 sdd-export 與 007 sdd-rebuild 的意圖與用法；那兩份 spec 保留為歷史，不修改。

原設計由 `/sdd-export` 在舊專案把原則、需求、經驗教訓與世代資訊整理成摘要，寫進舊專案的 `.sdd-export/`，
再由新專案的 `/sdd-rebuild` 讀取並留下 `.sdd-rebuild/lineage.json`。新設計中，養分就是舊專案的 constitution 與 spec
本身；只有一個指令 `/sdd-rebuild`，在新專案執行，舊專案完全不被寫入。新專案的 constitution 與 spec
本身就是下一次重生的養分，循環因此自然成立。

### User Story 1 - 以舊專案既有的 constitution 與 spec 重建 (Priority: P1)

維護者在已導入 Spec Kit 的新專案輸入 `/sdd-rebuild` 並指定舊專案的路徑。舊專案已有正規的 constitution 與 spec。
Claude 以它們的內容為準呈現摘要，維護者確認後，由 Spec Kit 在新專案重新產生 constitution 與 spec。

**Why this priority**: 以 SDD 開發的舊專案本來就有 spec；把它們原樣帶進新專案是重生最基本、最常見的用法。

**Independent Test**: 以一個有 constitution 與 3 份 spec 的舊專案，在空的新專案重建並全部保留，
確認新專案產生 1 份 constitution 與 3 份 spec，內容與舊文件一致，編號依相依順序重新排列，
沒有帶入 plan、tasks 與程式碼，且舊專案沒有任何檔案變動。

**Acceptance Scenarios**:

1. **Given** 新專案已導入 Spec Kit，舊專案有正規的 constitution 與 spec，**When** 以舊專案路徑執行 `/sdd-rebuild`，
   **Then** Claude 以舊 constitution 與各 spec.md 的內容為準呈現摘要：原則、功能清單與相依關係、建議的 spec 順序，
   不另外重寫成原則、需求、教訓與世代資訊的摘要。
2. **Given** 摘要已呈現，**When** 維護者尚未確認，**Then** 新專案的 constitution 與 spec 沒有任何變化。
3. **Given** 維護者確認，**When** 產生文件，
   **Then** constitution 由 speckit-constitution、每份 spec 由 speckit-specify 在新專案重新產生，
   spec 依相依順序重新編號，不沿用舊編號，也不逐字複製舊檔案。
4. **Given** 文件已產生，**When** 檢視新專案，**Then** 其中沒有來自舊專案的 plan、tasks 與程式碼。
5. **Given** 整個流程結束，**When** 檢查舊專案，**Then** 舊專案沒有任何檔案被新增、修改或刪除。
6. **Given** 文件已產生，**When** 流程結束，
   **Then** Claude 列出每份 spec 的位置與順序，說明下一步是 `/sdd-drive`，然後停止，不自動開始 plan 或實作。

---

### User Story 2 - 舊專案沒有或只有部分正規 spec 時，在重建中導出 (Priority: P1)

舊專案沒有 spec，或 spec 只涵蓋部分功能。`/sdd-rebuild` 先釐清舊專案的狀況，
從專案內容導出缺少的 spec，經維護者逐項確認後，由 Spec Kit 直接在新專案產生；導出的內容從不寫進舊專案。

**Why this priority**: 許多值得重生的舊專案沒有 spec；沒有這個能力，它們無法重生。

**Independent Test**: 指定一個只有程式碼、沒有 Spec Kit 的舊專案，確認導出的每項需求都附依據檔案，
疑點另外列出，確認後新專案產生 spec，而舊專案沒有任何檔案變動、也沒有被導入 Spec Kit。

**Acceptance Scenarios**:

1. **Given** 舊專案沒有正規 spec，**When** 執行 `/sdd-rebuild`，
   **Then** Claude 讀取舊專案的文件、設定、測試與程式結構，提出候選功能清單與每個功能的需求，
   MUST NOT 要求舊專案先導入 Spec Kit，也 MUST NOT 在舊專案產生 spec。
2. **Given** Claude 提出導出的需求，**When** 檢視摘要，
   **Then** 每項需求只描述程式碼目前實際的行為並附依據檔案；無法確定的標為待確認。
3. **Given** Claude 發現疑似 bug、文件與程式碼的矛盾或改進建議，**When** 呈現摘要，
   **Then** 這些與需求分開列出，由維護者逐項決定納入、修改或捨棄。
4. **Given** 舊專案的 spec 只涵蓋部分功能，**When** 執行 `/sdd-rebuild`，
   **Then** 已有 spec 的功能以 spec 為準，其餘從程式碼導出，並標明各自的來源。
5. **Given** 導出進行中，**When** 檢查 Claude 的動作，
   **Then** 全程只讀取舊專案，沒有執行建置、測試或其他會產生檔案的指令。

---

### User Story 3 - 逐項調整舊內容 (Priority: P1)

舊專案的原則與功能可能已零散或過時。維護者在重建時對每個原則與功能逐項決定保留、修改、合併或捨棄。
重建只處理舊專案已有的內容；全新需求在重建完成後另以 `/sdd-grill` 處理。

**Why this priority**: 重生不只是複製；在這個時間點整理舊內容，是新一代比舊一代好的關鍵。

**Independent Test**: 以含 4 個功能的舊專案重建，捨棄 1 個、合併 2 個、修改 1 個，
確認產生的 spec 數量與內容符合這些決定。

**Acceptance Scenarios**:

1. **Given** 舊專案的內容已讀取，**When** 維護者選擇逐項檢視，
   **Then** 每個原則與功能都可以被保留、修改、合併或捨棄，且一次只處理一個決定並附上建議。
2. **Given** 維護者的調整彼此矛盾，或與保留的原則衝突，**When** Claude 發現，**Then** 指出兩邊並要求維護者取捨。
3. **Given** 維護者在重建中提出舊專案沒有的全新需求，**When** Claude 處理，
   **Then** 不把它納入這次重建，並說明重建完成後以 `/sdd-grill` 處理。
4. **Given** 所有項目都有結論，**When** Claude 呈現最終摘要，
   **Then** 摘要列出保留、修改、合併、捨棄的項目與 spec 的順序，維護者確認後才產生文件。

---

### User Story 4 - 只剩一個指令 (Priority: P2)

維護者要重生專案時只需要記得 `/sdd-rebuild`。`/sdd-export` 不再提供，相關說明全部改為只用 `/sdd-rebuild`。

**Why this priority**: 指令合一後使用方式才與新的養分定義一致；它不影響重建本身能否完成，所以排在後面。

**Independent Test**: 部署後確認機器上沒有 sdd-export skill，且 README 與全域 CLAUDE.md 只說明在新專案執行 `/sdd-rebuild`。

**Acceptance Scenarios**:

1. **Given** 本功能完成並部署，**When** 檢視已部署的 skill，**Then** 沒有 sdd-export skill，只有 sdd-rebuild。
2. **Given** 本功能完成，**When** 閱讀 README 與全域 CLAUDE.md，
   **Then** 重生的說明只有「在新專案執行 `/sdd-rebuild <舊專案路徑>`」，沒有「在舊專案執行 `/sdd-export`」。
3. **Given** 舊專案留有舊版流程的 `.sdd-export/` 或 `.sdd-rebuild/lineage.json`，**When** 執行 `/sdd-rebuild`，
   **Then** Claude 在開始時提醒它們存在且不再使用，不讀取、不刪除它們。

### Edge Cases

- 新專案未導入 Spec Kit：回報並請維護者先執行 `/sdd-init`，不開始重建。
- 新專案已有 constitution 或 spec：不覆蓋，只提出舊專案內容與既有內容的差異，由維護者決定。
- 沒有指定舊專案：請維護者提供路徑，不自行搜尋。
- 指定的路徑不存在或不是專案：回報原因並停止，不產生任何文件。
- 舊專案與新專案是同一個目錄：回報並停止。
- 一次指定多個舊專案：只接受一個舊專案。
- 舊專案很大或是 monorepo：先請維護者縮小範圍，不一次讀完。
- 舊專案內容太少，無法提出有依據的需求：說明原因並停止。
- 相依套件與建置產物：排除在導出範圍之外。
- 舊專案內有機密檔案或檔案中出現機密值：不開啟機密檔案；機密值不出現在對話與文件中。
- 舊 spec 與程式碼矛盾：把兩邊都列出，由維護者決定。
- 舊內容或導出結果中標為待確認的項目：逐項請維護者決定，不當成事實寫入。
- 舊專案留有 `.sdd-export/` 或 `.sdd-rebuild/lineage.json`：提醒不再使用，不讀取、不刪除。
- 產生文件的過程中途失敗：回報已產生與未產生的文件，不自行補寫；再次執行時不重複產生已存在的 spec。
- 維護者中途結束：不產生文件；再次執行可接續。

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 維護者 MUST 能在新專案以 `/sdd-rebuild` 加上一個舊專案的路徑啟動重建；一次只接受一個舊專案。
- **FR-002**: 養分 MUST 是舊專案的 constitution 與 spec 本身；MUST NOT 另外重寫成原則、需求、教訓、世代資訊的摘要。
- **FR-003**: 本 skill MUST NOT 在舊專案新增、修改或刪除任何檔案，包括 `.specify/`、`specs/` 與任何其他位置。
- **FR-004**: 舊專案有正規的 constitution 與 spec 時，MUST 以舊 constitution 與各 spec.md 的內容為準，
  經維護者確認後由 speckit-constitution 與 speckit-specify 在新專案重新產生；MUST NOT 逐字複製舊檔案。
- **FR-005**: 舊專案沒有正規 spec 或 spec 不足時，MUST 在重建過程中從舊專案內容導出缺少的功能需求；
  已有 spec 的功能 MUST 以 spec 為準，並標明各項來源（spec 或程式碼）。舊專案 MUST NOT 需要先導入 Spec Kit。
- **FR-006**: 導出的需求 MUST 只描述程式碼目前實際的行為，且每項 MUST 附上依據的檔案；
  無法確定的 MUST 標為待確認，MUST NOT 寫成事實。
- **FR-007**: 疑似 bug、文件與程式碼的矛盾、改進建議 MUST 與需求分開列出，並由維護者逐項決定納入、修改或捨棄。
- **FR-008**: 讀取舊專案時 MUST 只讀取，MUST NOT 執行建置、測試或其他會產生檔案的指令；
  相依套件與建置產物 MUST 排除在外。
- **FR-009**: 本 skill MUST NOT 開啟機密檔案；機密值 MUST NOT 出現在對話與產生的文件中。
- **FR-010**: 舊專案過大時 MUST 先請維護者縮小範圍；內容不足以提出依據時 MUST 說明原因並停止。
- **FR-011**: 維護者 MUST 能對每個原則與功能逐項保留、修改、合併或捨棄；
  逐項討論時 MUST 一次只處理一個決定並附上建議；矛盾 MUST 被指出並由維護者取捨。
- **FR-012**: 重建 MUST 只處理舊專案已有的內容；維護者提出全新需求時，MUST 說明以 `/sdd-grill` 在重建完成後處理，
  MUST NOT 納入這次重建。
- **FR-013**: 產生文件前 MUST 呈現最終摘要：保留、修改、合併、捨棄的項目，以及 spec 的順序；
  維護者確認前 MUST NOT 寫入或修改新專案的 constitution 與 spec。
- **FR-014**: spec MUST 依相依順序重新編號，使編號等於建議的施工順序；MUST NOT 沿用舊專案的編號。
- **FR-015**: 產生的 constitution MUST 只包含確認過的原則；多出的規則 MUST 被移除，或先經維護者同意才保留。
- **FR-016**: 舊專案的 plan、tasks 與程式碼 MUST NOT 被帶入新專案。
- **FR-017**: 新專案已有 constitution 或 spec 時，MUST NOT 覆蓋它們；MUST 只提出差異，由維護者決定。
- **FR-018**: 本 skill MUST NOT 產生世代編號、世代紀錄（如 `.sdd-rebuild/lineage.json`）或獨立的經驗教訓文件。
- **FR-019**: 舊專案中的 `.sdd-export/` 與 `.sdd-rebuild/lineage.json` MUST NOT 被讀取或刪除；
  存在時 MUST 在開始時提醒維護者它們不再使用。
- **FR-020**: 新專案未導入 Spec Kit 時 MUST 回報並請維護者先執行 `/sdd-init`；未指定舊專案時 MUST 請維護者提供路徑，
  MUST NOT 自行搜尋；路徑不存在、不是專案，或新舊專案是同一目錄時，MUST 回報原因並停止，MUST NOT 產生任何文件。
- **FR-021**: 標為待確認的項目 MUST 逐項請維護者決定，MUST NOT 當成事實寫入。
- **FR-022**: 產生文件途中失敗時 MUST 回報已產生與未產生的文件，MUST NOT 自行補寫；
  再次執行 MUST NOT 重複產生已存在的 spec；中斷後 MUST 能接續。
- **FR-023**: 文件產生後 MUST 列出每份 spec 的位置與順序，說明下一步是 `/sdd-drive`，並 MUST 停止，
  MUST NOT 自動開始 plan 或實作。
- **FR-024**: 產生的文件 MUST 使用繁體中文，規範詞保留英文，除非新專案既有文件使用其他語言。
- **FR-025**: `/sdd-export` skill MUST 被移除；部署工具、README 與全域 CLAUDE.md 中「在舊專案執行 `/sdd-export`、
  在新專案執行 `/sdd-rebuild`」的說明 MUST 更新為只用 `/sdd-rebuild`。
- **FR-026**: 本 skill 在 Windows 與 Linux MUST 有相同的行為，且 MUST 有自動測試並在兩個平台的 CI 通過。
- **FR-027**: 本 skill MUST 以英文撰寫，其資料夾 MUST 包含一份繁體中文的 README 簡述。

### Key Entities

- **舊專案**: 重生的來源，以本機路徑指定；全程只被讀取。
- **養分**: 舊專案的 constitution 與 spec 本身；沒有正規 spec 的部分由重建過程從舊專案內容導出。
- **導出的需求**: 從舊專案程式碼導出的功能需求，附依據檔案；無法確定的標為待確認。
- **疑點**: 疑似 bug、矛盾與改進建議；經維護者決定後才可能成為需求。
- **重建決定**: 對每個原則與功能的處置：保留、修改、合併或捨棄。
- **重建摘要**: 呈現給維護者確認的最終結果，是在新專案產生文件的唯一依據。

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 重建完成後，舊專案被新增、修改或刪除的檔案數量為 0。
- **SC-002**: 維護者確認摘要之前，新專案的 constitution 與 spec 的異動數量為 0。
- **SC-003**: 舊專案有正規 spec 且全部保留時，100% 的舊 spec 在新專案都有對應的 spec。
- **SC-004**: 新專案中來自舊專案的 plan、tasks 與程式碼的數量為 0。
- **SC-005**: 產生的 spec 編號順序 100% 符合相依關係。
- **SC-006**: 從程式碼導出的需求中，100% 附有依據檔案或被標為待確認。
- **SC-007**: 產生的文件與對話中出現的機密值數量為 0。
- **SC-008**: 新專案既有的 constitution 與 spec 被覆蓋的數量為 0。
- **SC-009**: 重建後新專案留下的世代紀錄與獨立經驗教訓檔案數量為 0。
- **SC-010**: 部署後機器上的 sdd-export skill 數量為 0，README 與全域 CLAUDE.md 中提到 `/sdd-export` 的重生說明數量為 0。

## Assumptions

- 本功能修訂並取代 006 sdd-export 與 007 sdd-rebuild 的意圖與用法；`specs/006-sdd-export` 與 `specs/007-sdd-rebuild` 保留為歷史，不修改。
- 本功能也取代 001 部署工具與 002 全域 CLAUDE.md 中關於「6 個 SDD skill」與 `sdd-export` 的條文（001 FR-002、002 FR-006 等），
  檢查這些條文的測試一併更新；`specs/001-deploy-tool` 與 `specs/002-global-claude-md` 保留為歷史，不修改。
- （待確認）「正規的 constitution 與 spec」指舊專案以 Spec Kit 慣例存放的 constitution 與各功能的 spec.md；確切的判定方式尚未經維護者確認。
- 重要的經驗教訓若需延續，應寫進 constitution 或 spec，而不是另存成獨立文件。
- 舊專案必須能以本機路徑存取；跨機器時由維護者先取得舊專案的 repo。
- 本功能依賴 001 部署工具把 skill 安裝到機器上，以及新專案已由 003 sdd-init 導入 Spec Kit；完成後的實作由 008 sdd-drive 負責。
- 留給 plan 決定（不是本 spec 已做的決定）：中斷後接續的進度保存方式（比照 005 sdd-grill 與現行 007 的 `.specify/sdd-rebuild/`），細節由 plan 決定。
- 留給 plan 決定（不是本 spec 已做的決定）：現行 sdd-export、sdd-rebuild 的 skill、script 與測試如何改寫或移除，由 plan 決定。
- 沒有延後的項目。
