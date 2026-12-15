# Feature Specification: sdd-drive 可把 implement 交給 Claude 以外的模型

**Feature Branch**: `011-sdd-drive-other-models`

**Created**: 2026-12-15

**Status**: Draft

**Input**: User description: "sdd-drive 可不可以動用其他模型除了 claude：讀取 /sdd-models 產生的設定檔，把機械性的 implement 交給其他模型，以節省 Claude 用量。"

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 把機械性的 implement 交給其他模型 (Priority: P1)

維護者已用 `/sdd-models` 設定好模型，照常輸入 `/sdd-drive`。主 session 在每次要開 implement 子 session 前判斷工作性質，
機械性的交給設定檔中的模型，需要新設計或先前失敗過的用 Claude。plan、tasks 與對照檢查仍由 Claude 執行。

**Why this priority**: 這是本功能的目的：平時就把部分工作交給其他模型，以節省 Claude 用量。

**Independent Test**: 在已設定一個其他模型的機器上，對一份只有機械性工作的小型 spec 執行，
確認 implement 由該模型完成，其他階段由 Claude 完成，且回報列出使用的工具、模型與理由。

**Acceptance Scenarios**:

1. **Given** 設定檔有可用的模型且工作是機械性的，**When** 開始 implement，**Then** 由優先順序最高的可用模型執行。
2. **Given** 工作需要新設計，或該 spec 先前失敗過，**When** 開始 implement，**Then** 由 Claude 執行。
3. **Given** 設定檔有可用的模型，**When** 執行 plan、tasks 或對照檢查，**Then** 一律由 Claude 執行。
4. **Given** 其他模型回報 implement 完成，**When** 判定結果，**Then** 由腳本依檔案的實際狀態與測試判定，不採信模型的說法。
5. **Given** 流程開始，**When** 主 session 回報，**Then** 列出設定的模型，以及本專案是否被排除。

---

### User Story 2 - 模型不能用時自動換下一個 (Priority: P1)

其他模型可能在執行時才發現不能用，例如登入過期或額度用完。流程自動換下一個，全都不能用時由 Claude 接手，維護者不在時也不會停住。

**Why this priority**: 工具能不能用常常要到執行時才知道；沒有備援，流程會比只用 Claude 更容易中斷。

**Independent Test**: 設定兩個模型並讓第一個不能用，確認由第二個接手；再讓兩個都不能用，
確認由 Claude 從未完成的任務繼續，且失敗次數沒有增加。

**Acceptance Scenarios**:

1. **Given** 設定檔有兩個模型，**When** 第一個不能用，**Then** 改用第二個，並回報原因。
2. **Given** 清單中的模型全都不能用，**When** 執行 implement，**Then** 由 Claude 從未完成的任務繼續，不算失敗，並回報原因。
3. **Given** 模型做到一半才不能用，**When** 由下一個模型或 Claude 接手，**Then** 已完成的任務不重做。

---

### User Story 3 - 模型做失敗時停止，下次由 Claude 接手 (Priority: P1)

其他模型能執行，但沒有把工作做好。流程停止並回報，維護者可以先看它留下了什麼；再次輸入 `/sdd-drive` 時由 Claude 接手。

**Why this priority**: 後面的 spec 依賴前面的結果，做壞的成果不能往下傳。

**Independent Test**: 讓其他模型留下未完成的任務，確認流程停止、後面的 spec 沒有開始；再次執行，確認該 spec 的 implement 由 Claude 執行。

**Acceptance Scenarios**:

1. **Given** 其他模型執行後任務沒做完、改到不該改的檔案，或之後測試不通過，**When** 判定結果，**Then** 停止整個流程並回報使用的模型與原因。
2. **Given** 流程因此停止，**When** 維護者再次輸入 `/sdd-drive`，**Then** 該 spec 的 implement 由 Claude 接手。

---

### User Story 4 - 被排除或沒有設定的專案只用 Claude (Priority: P1)

維護者有不能外傳的專案，也有沒裝其他工具的機器。這些情況一律只用 Claude。

**Why this priority**: 把不能外傳的程式碼送出去是無法復原的；沒有設定時也不能影響原本的用法。

**Independent Test**: 分別在被排除的專案與沒有設定檔的機器上執行，確認啟動其他模型的次數為 0；再以損壞的設定檔執行，確認流程停止。

**Acceptance Scenarios**:

1. **Given** 專案被標記為排除，**When** 輸入 `/sdd-drive`，**Then** 全部階段由 Claude 執行，不把任何內容交給其他模型。
2. **Given** 沒有設定檔，**When** 輸入 `/sdd-drive`，**Then** 全部階段由 Claude 執行，行為與 `specs/008-sdd-drive` 相同。
3. **Given** 設定檔損壞，**When** 輸入 `/sdd-drive`，**Then** 不開任何子 session，停止並請維護者重新執行 `/sdd-models`。

### User Story 5 - 其他模型也平行執行任務 (Priority: P2)

tasks.md 中標 `[P]` 且可同時進行的任務，交給其他模型時也分批同時執行，規則與 Claude 一致。

**Why this priority**: 依序執行也能完成工作並節省 Claude 用量；平行執行是為了縮短時間。

**Independent Test**: 以兩個改不同檔案的 `[P]` 任務執行，確認由其他模型同時執行；再以兩個會改同一個檔案的任務執行，確認沒有同時執行。

**Acceptance Scenarios**:

1. **Given** 有多個可同時進行的 `[P]` 任務且由其他模型執行，**When** 執行 implement，**Then** 同時啟動多個外部工具，各做一個任務，數量不超過上限。
2. **Given** 查不到該工具的剩餘用量，**When** 啟動一批任務，**Then** 上限為 2 個，並在回報註明查不到用量。
3. **Given** 同一批中有任務做失敗，**When** 其他任務仍在執行，**Then** 讓它們做完並保留完成的任務，不開始新任務，之後停止整個流程並回報。
4. **Given** 同一批執行中模型變得不能用，**When** 換手，**Then** 只有未完成的任務由下一個模型或 Claude 繼續。

### Edge Cases

- 設定檔列出的工具已被移除：視為不能用，改用下一個模型或 Claude。
- 由 Claude 接手後遇到 Claude 的用量上限：依 `specs/008-sdd-drive` 的規則處理。
- 對照檢查找到漏做後補做：008 把它視為該 spec 的失敗，因此屬於「先前失敗過」，由 Claude 執行。

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `/sdd-drive` MUST 能把 implement 交給 Claude 以外的模型；plan、tasks 與對照檢查 MUST 一律由 Claude 執行，測試 MUST 仍由腳本親自執行。
- **FR-002**: 維護者 MUST 仍只需輸入 `/sdd-drive` 一個指令，過程不需要回答問題。
- **FR-003**: 主 session MUST 在每次開 implement 子 session 前依工作性質判斷：機械性的工作交給其他模型；需要新設計或該 spec 先前失敗過時 MUST 用 Claude。
- **FR-004**: 可用的模型 MUST 讀自 `/sdd-models` 產生的設定檔，並依其優先順序使用。
- **FR-005**: 一個模型不能用時，MUST 改用清單中的下一個；全都不能用時 MUST 改由 Claude 執行。
- **FR-006**: 因模型不能用而換手時，MUST 從未完成的任務繼續，MUST NOT 重做已完成的任務，且 MUST NOT 記為該 spec 的失敗。
- **FR-007**: 其他模型執行後任務沒做完、改到不該改的檔案或之後測試不通過時，MUST 停止整個流程並回報，MUST NOT 自動換手。
- **FR-008**: 因 FR-007 停止後維護者再次啟動時，該 spec 的 implement MUST 由 Claude 執行。
- **FR-009**: 專案被標記為排除時，MUST 只用 Claude，MUST NOT 把專案的任何內容交給其他模型。
- **FR-010**: 沒有設定檔時 MUST 全用 Claude，行為與 `specs/008-sdd-drive` 相同；本功能 MUST NOT 使其他工具成為 `/sdd-drive` 的必要條件。
- **FR-011**: 設定檔無法讀取或內容無效時，MUST 停止並回報，請維護者重新執行 `/sdd-models`；MUST NOT 開任何子 session。
- **FR-012**: 其他模型 MUST 遵守 008 對 implement 子 session 的所有限制，包括不 push、不修改 constitution 與 spec、不捨棄或覆蓋未提交的變更。
- **FR-013**: implement 是否完成 MUST 由腳本依檔案的實際狀態與測試判定，MUST NOT 採信模型的說法。
- **FR-014**: 流程開始時 MUST 回報設定的模型，以及本專案是否被排除。
- **FR-015**: 每次 implement MUST 回報使用的工具、模型與選擇的理由；改用下一個模型或 Claude 時 MUST 說明原因。
- **FR-016**: 其他模型執行 implement 時，MUST 依 `specs/009-sdd-drive-parallel-tasks` 的規則平行執行：只有標 `[P]` 且可同時進行的任務同時執行，
  每個外部工具各做一個任務；沒有標 `[P]` 或會改到同一個檔案的任務 MUST NOT 同時執行。執行任務的外部工具 MUST NOT 勾選 tasks.md 或 commit。
- **FR-017**: 同時執行的外部工具上限 MUST 使用 009 FR-006 的對照表，依該工具自己的剩餘用量比例決定，並在每批啟動前重新計算；
  查不到該工具的剩餘用量時，上限 MUST 為 2 個，且回報 MUST 註明。MUST NOT 以 Claude 的用量計算其他工具的上限。
- **FR-018**: 同一批中有任務做失敗時，MUST 讓已在執行的任務做完，保留並記錄完成的任務，MUST NOT 開始新任務，之後依 FR-007 停止。
- **FR-019**: 回報 MUST 列出其他模型執行的每一批任務、採用的上限、當時的剩餘用量，以及各任務使用的工具與模型。
- **FR-020**: 本功能在 Windows 與 Linux MUST 有相同的行為，且 MUST 有在兩個平台的 CI 上通過的自動測試。
- **FR-021**: `sdd-drive` 的 skill 文件 MUST 維持英文，其繁體中文 README MUST 更新以說明本功能。

### Key Entities

- **設定檔**: 由 `/sdd-models` 產生，包含有優先順序的模型與被排除的專案；本功能只讀取。
- **implement 嘗試**: 一次由某個工具與模型執行的 implement，記錄選擇的理由、結果與換手的原因。
- **不能用**: 模型無法執行工作（例如登入過期、額度用完），不算該 spec 的失敗。
- **做失敗**: 模型能執行，但結果沒有通過判定，算該 spec 的失敗。

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 由其他模型完成的 implement，其 Claude implement 子 session 數量為 0。
- **SC-002**: 被排除的專案啟動其他模型的次數為 0。
- **SC-003**: 沒有失敗時，維護者需要輸入的指令數為 1，需要回答的問題數為 0，包括其他模型全都不能用的情況。
- **SC-004**: 換手後被重做的已完成任務數為 0，該 spec 的失敗次數與換手前相同。
- **SC-005**: 其他模型做失敗後，編號在該 spec 之後的 spec 被開始處理的數量為 0。
- **SC-006**: 100% 的 implement 回報都列出工具、模型與理由。
- **SC-007**: 會改到同一個檔案的任務被同時執行的次數為 0；同時執行的外部工具數量超過上限的次數為 0。

## Assumptions

- 依賴 `specs/008-sdd-drive`（被擴充的功能）、`specs/009-sdd-drive-parallel-tasks`（平行執行的規則）與 `specs/010-sdd-models`（產生設定檔）。
  008 與 009 的 spec 不修改；本 spec 沒有提到的行為依 008 與 009。由 Claude 執行的 implement 依 009，不受本功能影響。
- 本功能的目的是節省 Claude 用量，不是只在用量上限時備援，也不是為了取得第二意見。
- Claude 不必放進清單，永遠是最後的備援。
- 留給 plan 決定：claude、agy、copilot 各自如何啟動與取得結果。
- 留給 plan 決定：如何辨別「不能用」與「做失敗」。
- 留給 plan 決定：外部工具的權限與時間限制。
- 留給 plan 決定：由誰協調外部工具的平行執行、勾選任務與 commit，以及各工具的剩餘用量能否查得。
