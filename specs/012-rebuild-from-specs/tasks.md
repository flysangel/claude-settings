---

description: "012 sdd-rebuild 以舊專案的 constitution 與 spec 重生：任務清單"
---

# Tasks: sdd-rebuild 以舊專案的 constitution 與 spec 重生

**Input**: `/specs/012-rebuild-from-specs/` 的 spec.md、plan.md、research.md、data-model.md、contracts/cli.md、contracts/skill.md、quickstart.md

**Prerequisites**: plan.md、spec.md（皆已具備）

**Tests**: 要求。FR-026 規定 MUST 有自動測試並在兩個平台的 CI 通過，因此每個 user story 都有測試任務；測試指令為 `uv run --with pytest pytest`。

**Organization**: 依 user story 分組。`sdd_rebuild.py` 是單一檔案，同一檔案的任務不標 [P]；不同檔案才可平行。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 可平行（不同檔案、不依賴未完成的任務）
- **[Story]**: US1–US4，對應 spec.md 的 user story
- 路徑以 repo 根目錄為準；`data-model.md` 一律指 `specs/012-rebuild-from-specs/data-model.md`

## 實作順序的限制（來自 plan.md）

1. 先把掃描移入 `sdd_rebuild.py` 並改寫它，再刪除 `sdd-export`；順序相反會讓中間的 commit 無法測試。
2. 刪除 `sdd-export` 與更新 README、`home/CLAUDE.md`、`test_claude_md.py` 放在同一個 commit。
3. `specs/001`、`002`、`006`、`007` 與 `tools/deploy.py` 不修改。

---

## Phase 1: Setup

**Purpose**: 確認基準，避免改寫時失去對照

- [X] T001 在 repo 根目錄執行 `uv run --with pytest pytest`，把通過與略過的數量記在 `specs/012-rebuild-from-specs/research.md` R12 之後的一行備註（基準應約為 2480 passed、9 skipped）
- [X] T002 [P] 閱讀現行 `home/skills/sdd-export/scripts/sdd_export.py` 的唯讀掃描（排除規則、`Scan`、範圍檢查、大小門檻、機密檔名判定）與 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 的進度、`claim`、`focus`、`clear`，不寫檔；結論只用於後續任務

---

## Phase 2: Foundational（阻擋所有 user story）

**Purpose**: 把 `sdd_rebuild.py` 改成 schema 2、移入掃描、移除養分與世代，並讓 `check` 可用

**⚠️ CRITICAL**: 完成前不得開始任何 user story

- [X] T003 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 移入 `sdd_export.py` 的唯讀掃描（排除類別 `ignored`、`dependency`、`build`、`tooling`、`generated`、`secret`、`binary`、`large`、`planning`；範圍檢查；大小門檻 1500 個檔案／10 MB／兩個以上含套件資訊檔的區域；機密檔名判定），機密樣式直接用相鄰 `sdd_grill.py` 的 `SECRET_PATTERNS`；依 data-model.md `OldProject.inventory`、`OldProject.state`
- [X] T004 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 實作 `OldProject.documents` 與 `OldProject.irregular` 的正規文件判定（單一函式，research.md R2：constitution 為 `.specify/memory/constitution.md`、spec 為 `specs/<資料夾>/spec.md`，一般檔案、UTF-8、非空白、非範本；`sha256` 以 LF 統一後計算）與 `OldProject.leftovers`（只 `lstat` 判斷 `.sdd-export`、`.sdd-rebuild/lineage.json`，不開檔）
- [X] T005 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 移除養分、匯出載入、世代紀錄與教訓的所有程式，以及對 `sdd_export.py` 的 `importlib` 載入；保留 `sdd_grill.py` 的載入，缺少時回報 `dependency`（離開碼 3）
- [X] T006 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 實作進度 schema 2 的讀寫（data-model.md `Progress.schema`、`Progress.tool`、`Progress.phase`、`Progress.stage`；未列出的欄位一律拒收；原子寫入；`.specify/sdd-rebuild/` 的 `.gitignore`；有不明檔案時回報 `conflict`）與 schema 1 的 `progress-outdated`
- [X] T007 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 實作 `check`：輸出欄位與 contracts/cli.md 相同，reason 與離開碼依表的順序（`speckit-missing`、`speckit-incomplete`、`old-required`、`old-missing`、`old-not-folder`、`old-empty`、`same-project`、`old-inside-new`、`new-inside-old`、`progress-unreadable`、`progress-outdated`、`old-mismatch`），輸出 `next.step` 與 `changed`、`source_changed`；舊專案只讀，路徑一律 `/`
- [X] T008 在 `tests/conftest.py` 移除 export 與 lineage 的 helper，改寫 rebuild 的 helper（建立舊專案、新專案、已導入 Spec Kit 的假專案；假機密在執行時組成）
- [X] T009 [P] 新增 `tests/unit/test_sdd_rebuild_scan.py`：移植 `test_sdd_export.py` 中仍適用的掃描測試（排除類別、範圍、大小門檻、機密檔不開啟、`planning` 排除），並加入「每個指令前後比對整棵舊專案（含 `.git/`）的內容與修改時間」的零異動測試（FR-003、FR-008、SC-001）
- [X] T010 改寫 `tests/unit/test_sdd_rebuild.py` 的 `check` 部分：覆蓋 contracts/cli.md 每個 reason 與離開碼、`leftovers` 只判斷存在不讀取（FR-019）、schema 1 進度為 `progress-outdated`、未知欄位拒收、`dependency` 缺少 sdd-grill
- [X] T011 刪除 `tests/unit/test_sdd_rebuild_generations.py` 與 `tests/unit/fixtures/sdd_rebuild/` 中的 lineage fixture（FR-018）
- [X] T012 執行 `uv run --with pytest pytest tests/unit/test_sdd_rebuild.py tests/unit/test_sdd_rebuild_scan.py tests/unit/test_sdd_secret_patterns.py`；`test_sdd_secret_patterns.py` 改為只驗 sdd-grill 的樣式並確認 sdd-rebuild 用的是同一份

**Checkpoint**: `sdd_rebuild.py` 已不依賴 `sdd_export.py`，`check` 與掃描測試通過

---

## Phase 3: User Story 1 - 以舊專案既有的 constitution 與 spec 重建 (Priority: P1) 🎯 MVP

**Goal**: 舊專案有正規 constitution 與 spec 時，以其內容為準，確認後在新專案依相依順序重新產生

**Independent Test**: 1 份 constitution 與 3 份 spec 的舊專案、空的新專案：全部保留並確認後，產生 1 份 constitution 與 3 份 spec、依相依順序編號、沒有 plan／tasks／程式碼、舊專案零異動；確認前新專案的 constitution 與 `specs/` 零異動

### Tests for User Story 1

- [X] T013 [P] [US1] 在 `tests/unit/test_sdd_rebuild.py` 加入 `save` 的測試：第一次取得快照（`snapshot` 為 `created`）、`text` 已遮蔽機密行、拒收含疑似機密的內容（`secret`，只回報 `path`）、腳本負責的欄位不論輸入都忽略、`confirmed` 之後的 `frozen`、`--refresh-source`（`refreshed`、`kept`）
- [X] T014 [P] [US1] 在 `tests/unit/test_sdd_rebuild.py` 加入 `confirmed` 檢查的測試：data-model.md「驗證規則」表的 `undecided`、`uncovered-document`、`disposition`（`keep`）、`order`、`existing-spec`、`constitution`、`language`、`empty`，以及 `preview` 的 `summary`；確認前新專案 constitution 與 `specs/` 零異動（SC-002）
- [X] T015 [P] [US1] 在 `tests/unit/test_sdd_rebuild.py` 加入 `claim`、`verify`、`focus`、`clear` 的測試：`no-progress`、`not-next`、`none`、`ambiguous`、`mismatch`、`secret`；既有 constitution 與 spec 被改動時 `mismatch-documents`；`focus` 只改 `feature.json` 的 `feature_directory` 且重複執行結果相同；`clear` 只移除自己建立的檔案；中斷後 `next` 為 `claim` 而非重複產生（FR-022）；結束後沒有世代紀錄（SC-009）

### Implementation for User Story 1

- [X] T016 [US1] 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 實作 `save`：驗證格式、`id`、無未知欄位、無程式碼區塊、無疑似機密、`kind` 與 `from` 一致、`depends_on` 只指向前面的功能、`document` 在快照中；取得與保存 `Progress.source` 快照（`text` 遮蔽）與 `Progress.baseline`、`saved_at`、`fingerprint`；欄位依 data-model.md `Item.id`、`Item.kind`、`Item.origin`、`Item.document`、`Item.decision`、`Progress.generation`、`Progress.constitution`；`reason` 依 contracts/cli.md（`invalid`、`secret`、`frozen`、`source`、`conflict`、`os-error`）
- [X] T017 [US1] 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 實作 `phase` 變為 `confirmed` 的檢查（`undecided`、`pending`、`evidence`、`uncovered-document`、`disposition`、`doubt-target`、`order`、`existing-spec`、`constitution`、`language`、`empty`，皆如 data-model.md「驗證規則」），並實作 `preview`（唯讀，輸出 contracts/cli.md 規定的 `summary`）；`target` 項目欄位依 data-model.md `Target.from`、`Target.depends_on`、`Target.existing_spec`、`Target.spec_dir`、`Target.reviewed`
- [X] T018 [US1] 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 實作 `claim`、`verify`、`focus`、`clear` 與 `next` 的狀態轉換（constitution：`pending`→`written`→`reviewed` 或 `not-needed`；每個功能 specify→claim→review；`confirmed` 後凍結，只有 `generation`、`reviewed` 往前、`spec_dir` 只由 `claim` 改變，`target.governance` 可新增 `from` 為 `[]` 的項目）
- [X] T019 [US1] 改寫 `home/skills/sdd-rebuild/SKILL.md`（英文）：frontmatter（`name: sdd-rebuild`、`argument-hint: "<old project path>"`、`disable-model-invocation: true`、description）、contracts/skill.md 的全程規則 1–11，以及階段 1（開始）、6（摘要與確認）、7（constitution）、8（spec）、9（結束：`focus`→列出位置與順序→`clear`→說明下一步是 `/sdd-drive` 並停止）；不指定編號、舊編號的引用換成新 spec 或功能名稱、不附舊專案檔案路徑；確認前不呼叫 `speckit-*`、不執行 `claim`、`focus`
- [X] T020 [US1] 改寫 `tests/unit/test_sdd_rebuild_skill.py` 的內容檢查：frontmatter、全程規則 1–11、階段 1/6/7/8/9 的必要行為、不含 `lineage`、世代、教訓、`sdd-export`、`.sdd-export` 作為使用步驟（只允許出現在「不讀、不刪」的提醒）
- [X] T021 [US1] 執行 `uv run --with pytest pytest tests/unit/test_sdd_rebuild.py tests/unit/test_sdd_rebuild_skill.py`，確認通過

**Checkpoint**: 有正規文件的舊專案可從頭到尾重建（以自動測試與模擬產生的資料夾驗證）

---

## Phase 4: User Story 2 - 舊專案沒有或只有部分正規 spec 時，在重建中導出 (Priority: P1)

**Goal**: 沒有或不足的 spec 在重建中從舊專案內容導出，每項附依據，疑點另列，舊專案不被導入 Spec Kit 也不被寫入

**Independent Test**: 只有程式碼的舊專案：每項導出需求附依據或標為待確認，疑點另列，假機密不出現，舊專案零異動且未被導入 Spec Kit

### Tests for User Story 2

- [X] T022 [P] [US2] 在 `tests/unit/test_sdd_rebuild_scan.py` 加入 `files` 與 `show` 的測試：`files` 的 `scope`、`too_large`（只含正規文件）、`masked`、`skipped`、`secret_files`、範圍不存在或在專案外為 `usage`；`show` 的 `from`（`snapshot`／`old`）、`range`、`withheld`、`[line N withheld: looks like a secret]` 與行號不變、私鑰整段遮蔽、不可讀檔案為 `not-readable` 且附排除類別、機密檔不被開啟；輸出不含機密值（FR-009、SC-007）
- [X] T023 [P] [US2] 在 `tests/unit/test_sdd_rebuild.py` 加入導出需求與疑點的測試：`DerivedRequirement` 的 `evidence` 必須是可讀檔案、新增依據在舊專案無法存取時為 `source`、`pending` 未決定時拒絕確認（`pending`）、`evidenced` 無依據時拒絕（`evidence`）、`unconfirmed` 疑點必須逐項決定、`doubt-target`；SC-006

### Implementation for User Story 2

- [X] T024 [US2] 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 實作 `files`（含 `--scope`、重複的 `--old` 為 `usage`、`too_large` 時只列正規文件）與 `show`（快照優先、`--lines`、遮蔽、`not-readable`）；舊專案不可用時使用 check 的 `old-*` reason
- [X] T025 [US2] 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 的 `save` 加入導出內容的驗證：欄位依 data-model.md `Item.derived`、`DerivedRequirement.text`、`DerivedRequirement.evidence`、`DerivedRequirement.status`、`Doubt.id`、`Doubt.kind`、`Doubt.text`、`Doubt.evidence`、`Doubt.item`、`Doubt.decision`、`Doubt.result`、`Doubt.target`、`Progress.scope`；`origin` 為 `document` 時 `derived` 為 `[]`，其餘至少一項；新增的 `evidence` 必須是掃描結果中可讀的檔案，先前已存的不重查
- [X] T026 [US2] 擴充 `home/skills/sdd-rebuild/SKILL.md` 的階段 2（判定來源：呈現 `documents` 與 `irregular`，請維護者確認、決定是否導出、過大時先縮小範圍）與階段 3（讀取：先 `save` 取得快照，再以 `show` 讀正規文件；導出時讀文件、設定、測試與程式結構；需求只寫目前行為並附依據；疑點另列；內容不足時說明並停止）；加入全程限制：只讀 `files` 列出的檔案、一次一個路徑、不對舊專案 Grep 或 Glob、不在舊專案執行指令、不要求舊專案導入 Spec Kit
- [X] T027 [US2] 在 `tests/unit/test_sdd_rebuild_skill.py` 加入階段 2、3 與唯讀規則的內容檢查，以及部分涵蓋時標明各項來源（spec 或程式碼）的檢查
- [X] T028 [US2] 執行 `uv run --with pytest pytest tests/unit/test_sdd_rebuild.py tests/unit/test_sdd_rebuild_scan.py tests/unit/test_sdd_rebuild_skill.py`，確認通過

**Checkpoint**: US1 與 US2 皆可獨立運作

---

## Phase 5: User Story 3 - 逐項調整舊內容 (Priority: P1)

**Goal**: 每個原則與功能可保留、修改、合併或捨棄；一次一個決定並附建議；矛盾被指出；全新需求轉到 `/sdd-grill`

**Independent Test**: 4 個功能的舊專案，捨棄 1、合併 2、修改 1，產生的 spec 數量與內容符合決定

### Tests for User Story 3

- [X] T029 [P] [US3] 在 `tests/unit/test_sdd_rebuild.py` 加入 `disposition` 的完整測試：`keep` 恰好一個 `target` 項目且 `from` 只有它、`changes` 為空；`modify` 有 `changes`／`dropped` 需求／納入疑點；`merge` 的 `from` 至少兩個；`drop` 不在任何 `from`；納入疑點到 `keep` 項目時回報 `disposition`；「捨棄 1、合併 2、修改 1」產生 2 個 feature 的情境
- [X] T030 [P] [US3] 在 `tests/unit/test_sdd_rebuild_skill.py` 加入階段 5 與全新需求的內容檢查：先問全部保留或逐項檢視、疑點與待確認一律逐項問、一次一個決定且建議選項在最前並附理由、矛盾引用兩邊並請取捨、不納入全新需求並說明以 `/sdd-grill` 處理

### Implementation for User Story 3

- [X] T031 [US3] 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 實作 `disposition` 規則與 `Item.reason`、`Target.changes` 的處理（data-model.md `Item.decision`、`Item.reason`、`Target.changes`、`Target.from`；`drop` 的 `reason` 可為 `null`），並確保 `target` 每個項目都以 `from` 指向舊項目、不存在「新增」（research.md R7）
- [X] T032 [US3] 擴充 `home/skills/sdd-rebuild/SKILL.md` 的階段 4（新專案既有內容：逐項呈現差異，由維護者決定對應、另外產生或捨棄；不改既有 spec）與階段 5（逐項決定）；加入「不納入全新需求」的規則與維護者中途結束時的處理（確認進度已存並說明沒有產生文件）
- [X] T033 [US3] 在 `tests/unit/test_sdd_rebuild.py` 加入新專案既有 constitution／spec 的測試：`constitution` 只能 `keep` 或 `amend`、`existing_spec` 對應不重複、既有檔案以指紋驗證未被覆蓋（FR-017、SC-008）
- [X] T034 [US3] 執行 `uv run --with pytest pytest tests/unit/test_sdd_rebuild.py tests/unit/test_sdd_rebuild_skill.py`，確認通過

**Checkpoint**: US1–US3 皆可獨立運作

---

## Phase 6: User Story 4 - 只剩一個指令 (Priority: P2)

**Goal**: 移除 `/sdd-export`；README 與全域 CLAUDE.md 只說明在新專案執行 `/sdd-rebuild`

**Independent Test**: 部署後機器上沒有 sdd-export，README 與 `home/CLAUDE.md` 沒有 `sdd-export` 字樣

### Tests for User Story 4

- [X] T035 [P] [US4] 在 `tests/unit/test_deploy.py` 新增測試：整個 skill 資料夾從來源消失後，重新部署會刪除機器上未被修改的檔案與空資料夾；被使用者改過的檔案以衝突回報並停止（research.md R9）
- [X] T036 [P] [US4] 改寫 `tests/unit/test_claude_md.py`：SDD 節仍是 5 條規則、重生規則只有一條且為「在新專案執行 `/sdd-rebuild <舊專案路徑>`」、不含 `sdd-export`；另加檢查 repo 根目錄 `README.md` 不含 `sdd-export`、SDD skill 數量為 5

### Implementation for User Story 4

- [X] T037 [US4] 在同一個 commit 內完成：刪除 `home/skills/sdd-export/`（整個資料夾）、`tests/unit/test_sdd_export.py`、`tests/unit/test_sdd_export_skill.py`、`tests/unit/fixtures/sdd_export/`；改寫 `README.md`（刪除「從舊專案匯出養分」一節，「在新專案以養分重建」改為以舊專案的 constitution 與 spec 重建，只說明一個指令，skill 數量為 5，移除第 8 行與 97–110 行附近對 `sdd-export`、`.sdd-export/`、`lineage.json` 的說明）；改寫 `home/CLAUDE.md` 第 29 行的規則為「請我在新專案執行 `/sdd-rebuild <舊專案路徑>`」並保持「規則 + 預期」兩行格式，預期說明在新專案執行且舊專案不會被寫入
- [X] T038 [P] [US4] 在 `home/skills/sdd-grill/scripts/sdd_grill.py` 只改提到 sdd-export 副本的註解，行為不變
- [X] T039 [P] [US4] 改寫 `home/skills/sdd-rebuild/README.md`（繁體中文）：用途、`/sdd-rebuild <舊專案路徑>` 用法、前置需求（新專案已 `/sdd-init`、`uv`、同時部署 sdd-grill）、舊專案不被寫入、沒有 spec 時會導出、進度位置 `.specify/sdd-rebuild/` 與接續方式、下一步 `/sdd-drive`（FR-027）
- [X] T040 [US4] 在 `tests/unit/test_sdd_rebuild_skill.py` 加入 README 內容檢查（上述各項皆出現、不含 `sdd-export` 的使用說明、不含世代與教訓）
- [X] T041 [US4] 執行 `uv run --with pytest pytest`（全部測試），確認通過；SDD 相關檔案中 `grep -rn "sdd-export" README.md home/` 只剩 0 筆

**Checkpoint**: 全部 user story 完成

---

## Phase 7: Polish & Cross-Cutting

- [X] T042 [P] 確認路徑在 Windows 與 Linux 輸出一致（`/` 分隔、UTF-8、LF；Windows 路徑比較不分大小寫）：檢視 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 與 `tests/unit/test_sdd_rebuild_scan.py`，補上缺少的平台測試（FR-026、constitution II）
- [X] T043 [P] 確認 `.github/workflows/ci.yml` 的 `test` job 已在兩個平台執行 `uv run --with pytest pytest`，不需修改；若有不同，只在 tasks.md 的 Notes 記錄
- [X] T044 確認腳本 inline metadata 為 `dependencies = []`、只用標準函式庫、以 `uv run` 執行（constitution VII）；確認 `tools/deploy.py`、`specs/001`、`specs/002`、`specs/006`、`specs/007` 沒有被修改（`git diff main --stat`）
- [X] T045 依 `specs/012-rebuild-from-specs/quickstart.md` 逐項核對自動測試已涵蓋的情境（1、2、3、5、7、8、9、10、11 的腳本部分），差異記在 Notes

---

## Dependencies & Execution Order

- Phase 1 → Phase 2（阻擋所有 story）→ Phase 3（US1，MVP）→ Phase 4（US2）→ Phase 5（US3）→ Phase 6（US4）→ Phase 7
- `sdd_rebuild.py` 與 `SKILL.md` 是單一檔案，US1–US3 的實作任務因此依序進行；測試任務（不同區段、先寫）可在實作前平行撰寫。
- US4 必須在 Phase 2 之後（`sdd_rebuild.py` 已不依賴 `sdd_export.py`）；T037 為單一 commit。
- T012、T021、T028、T034、T041 是各階段的檢查點，失敗時先修復才能進入下一階段。

### Parallel Opportunities

- Phase 2：T009 與 T010 在 T007 完成後可平行（不同檔案）
- US1：T013、T014、T015 可平行撰寫（同檔不同區段，合併時留意）
- US2：T022 與 T023；US3：T029 與 T030；US4：T035、T036、T038、T039
- Polish：T042、T043

## Implementation Strategy

- **MVP**：Phase 1–3（US1）。有正規 constitution 與 spec 的舊專案即可重建。
- **增量**：US2（導出）→ US3（逐項決定）→ US4（移除 sdd-export 與文件）；每個階段結束都跑全部測試。
- 每完成一組任務就 commit 一次，不 push。

## Notes

- 需要維護者或 push 才能完成的事項（不是任務）：
  - 人工驗收 quickstart.md 的情境 1–11（需要先以 `uv run tools/deploy.py` 部署此分支並在實際 Claude 對話中執行）。
  - push 後確認 Linux 與 Windows 的 CI 皆通過。
  - 「正規的 constitution 與 spec」的精確判定規則仍待維護者確認（research.md R2 為工作假設）。
  - 維護者機器上的 `~/.claude/` 由重新部署更新，本功能不直接修改。
- 實作紀錄（T042–T045）：
  - T043：`.github/workflows/ci.yml` 的 `test` job 已在 ubuntu-latest 與 windows-latest 執行 `uv run --with pytest pytest -v`，未修改。
  - T044：`dependencies = []`、只用標準函式庫（`test_sdd_rebuild_skill.py` 檢查）；`tools/` 與 `specs/001`、`002`、`006`、`007` 對 main 沒有差異。
  - T045：quickstart 情境 1、2、3、5、7、8、9、10、11 的腳本部分皆有自動測試（零異動、確認前不寫入、假機密不外露、
    捨棄／合併／修改、`claim` 接續、既有 constitution 與 spec 以指紋驗證、`leftovers` 只判斷存在、`check` 的 reason、部署刪除整個 skill）。
    情境 4（來源標示）與 6（全新需求）屬對話行為，只有 SKILL.md 的內容檢查，需人工驗收。
  - 全部測試在 Linux 為 1202 passed、8 skipped（移除 sdd-export 與世代測試後的數量）。
- 實作決定（T051–T055）：
  - T052：在 `save` 而不是 `confirm_problems` 檢查，因為要看前一次存檔的 `phase`；`deciding` 的進度本來就不能有這種項目，`preview` 不受影響。
    以 `invalid` 回報並指出 `target.governance[n].from`，沿用 T046 的 reason，不新增 reason。
  - T055：`Scan` 直接採用 `read_documents` 的結果，讓「正規文件」只有一處判定（R2）；同資料夾的其他檔案仍照原規則排除。
  - T051：`evidence` 不交給 `speckit-specify`，因為 spec 不得附舊專案的檔案路徑；修改或疑點結論與舊文字不同時，以前者為準。
- 實作決定（T056–T057）：
  - T056：類別回報目標的排除類別（例如 `secret`），讓維護者知道原因。有 git 時目標必須在 `git ls-files` 的清單中，
    否則連結可繞過 gitignore；constitution 依 R2 例外。連結指向一般可讀檔案時仍可讀。
  - T057：只看含 `spec.md` 的新資料夾（與 `claim` 的候選相同）。沒有 `spec.md` 的資料夾不會記進 `baseline`，
    之後仍可 `claim`；若也拒絕，確認前就存在的空資料夾會讓進度永遠無法退回。

---

## Phase 8: Convergence

- [x] T046 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 拒絕 `from` 為 `[]` 的 `target` 項目（principles、features 一律拒絕；governance 只有在 `confirmed` 之後新增時允許），並在 `tests/unit/test_sdd_rebuild.py` 加入測試；目前含全新 feature 與 principle（`from: []`）的進度可以成功確認 per FR-012、US3/AC3、data-model.md `Target.from` (contradicts)
- [x] T047 在 `home/skills/sdd-rebuild/SKILL.md` 補上操作 `save` 所需的說明：完整進度 JSON 由 stdin 輸入（每次整份取代）、data-model.md 的所有進度欄位與允許值（含 item、derived、doubt、target、`generation`，以及 action 為 `keep`／`none` 時 `generation.constitution` 為 `not-needed`）、各指令的參數，以及 `save`／`preview`／`claim` 可修正的 reason（`invalid`、`secret`、`frozen`、`source`、`conflict`、`none`、`ambiguous`、`mismatch` 等）如何處理，避免依規則 11 一律停止；並在 `tests/unit/test_sdd_rebuild_skill.py` 檢查 SKILL.md 的欄位與允許值和腳本一致 per FR-022、contracts/skill.md 全程規則 8、plan: SKILL.md 與腳本的分工 (partial)
- [x] T048 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 讓 `show` 與 `save` 對新增 `evidence` 的檢查使用和 `files` 相同的可讀集合：目前範圍 `too_large` 時只接受正規文件，其餘回報 `not-readable`／`invalid`；確認尚未存檔的 `--scope` 縮小範圍後仍有可行的讀取步驟，並加入測試 per FR-010、contracts/cli.md show (partial)
- [x] T049 在 `home/skills/sdd-rebuild/SKILL.md` 階段 3 明寫：已有正規 spec 的功能以 spec 為準，只從其他內容導出沒有 spec 的功能，spec 與程式碼矛盾時以 `contradiction` 列出兩邊由維護者決定，並以 `origin` 標明來源；在 `tests/unit/test_sdd_rebuild_skill.py` 加入對應的內容檢查 per FR-005、US2/AC4 (partial)
- [x] T050 修正 `home/skills/sdd-rebuild/README.md`「機密與舊專案」一節：不開啟的是依檔名判定的機密檔案，不是「含疑似機密的檔案」；後者仍可讀，只遮蔽疑似機密的行 per FR-009、FR-027 (partial)

---

## Phase 9: Convergence

- [x] T051 在 `home/skills/sdd-rebuild/SKILL.md` 階段 8 明寫每個功能交給 `speckit-specify` 的內容是 data-model.md 規定的全部來源：`from` 各項正規文件的 `show` 內容、狀態不是 `dropped` 的導出需求、`changes`、納入此功能的疑點 `result`（導出的功能沒有文件可 `show`）；目前只寫「print the sources with `show`」並以該內容產生，會漏掉修改與導出的需求。階段 7 的原則與治理規則同樣補上導出需求與疑點 `result`，並在 `tests/unit/test_sdd_rebuild_skill.py` 加入內容檢查 per FR-004、US3/AC4、data-model.md Target 的項目 (partial)
- [x] T052 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 拒絕在 `phase` 由 `deciding` 變為 `confirmed`（或第一次存檔就是 `confirmed`）的那次 `save` 夾帶 `from` 為 `[]` 的 `target.governance` 項目，只有先前已是 `confirmed` 時才可新增，並在 `tests/unit/test_sdd_rebuild.py` 加入測試；目前這樣的存檔會成功，沒有來源且未出現在摘要的規則因此被當成已確認 per FR-012、FR-013、data-model.md 狀態轉換 (contradicts)
- [x] T053 在 `home/skills/sdd-rebuild/SKILL.md` 階段 2、3 與 `too-large` 的處理說明中明寫：維護者選定的範圍必須以 `scope: {derive: true, paths: [...]}` 用 `save` 存檔後，`show` 與 `evidence` 檢查才會採用；目前只說以 `files --scope` 縮小範圍，但 `show` 只看已存的 `scope`，照做仍會得到 `too-large`。在 `tests/unit/test_sdd_rebuild_skill.py` 加入內容檢查 per FR-010、T048 (partial)
- [x] T054 在 `home/skills/sdd-rebuild/SKILL.md` 階段 3 明寫：讀正規文件時，文件中標為待確認（或 NEEDS CLARIFICATION）的每個項目都要列為 `unconfirmed` 疑點，即使選擇全部保留也逐項請維護者決定；目前只列出 `unconfirmed` 這個值，沒有說明它的用途。在 `tests/unit/test_sdd_rebuild_skill.py` 加入內容檢查 per FR-021、spec Edge Cases、data-model.md Doubt (partial)
- [x] T055 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 讓 `check` 判定為正規文件的每份 spec 都在 `files` 與 `show` 的可讀集合中，不受 gitignore 與資料夾名稱排除（例如 `specs/build/spec.md`、被忽略的 `specs/`）影響；目前只有 constitution 有此處理，這些 spec 不會列在 `files`，取得快照前 `show` 回報 `not-readable`。在 `tests/unit/test_sdd_rebuild_scan.py` 加入測試 per FR-004、contracts/cli.md files、data-model.md OldProject (partial)

---

## Phase 10: Convergence

- [x] T056 CRITICAL：在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 的 `file_category` 讓符號連結除了自己的路徑，也以解析後目標在舊專案內的相對路徑套用全部排除規則（機密檔名與機密資料夾、`planning`、相依套件、建置產物、`tooling` 等），且在開檔前判定；目前只檢查目標是否在專案內，`settings.txt -> .env` 會被 `files` 列為可讀、`show` 會開啟並印出未遮蔽的內容，指向 `specs/<名稱>/plan.md` 或 `node_modules/` 內檔案的連結也可讀。在 `tests/unit/test_sdd_rebuild_scan.py` 加入測試（有 git 與沒有 git；平台無法建立符號連結時略過） per FR-009、FR-008、FR-016、Constitution V (contradicts)
- [x] T057 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 的 `frozen_problem` 讓 `confirmed` 退回 `deciding` 時也比對新專案的實際檔案與 `baseline`：constitution 已改變，或已有尚未 `claim` 的新 spec 資料夾時，以 `frozen` 拒絕；目前只看 `spec_dir` 與 `generation.constitution`，文件已產生但尚未記錄時仍可退回，再次確認會把它們記進新的 `baseline`，該 spec 因此無法 `claim` 而會重複產生。在 `tests/unit/test_sdd_rebuild.py` 加入測試 per FR-022、data-model.md 狀態轉換 (partial)

---

## Phase 11: Convergence

- [X] T058 在 `home/skills/sdd-rebuild/SKILL.md` 階段 4 與 7 明寫新專案已有 constitution 時的做法：階段 4 逐項呈現新舊原則與治理規則的差異，由維護者決定 `keep` 或 `amend`；`amend` 時只把增補與修改交給 `speckit-constitution`，並要求其餘內容維持原樣；雙向比對時，原本就在新專案 constitution 中的規則不算「多出的規則」，MUST NOT 移除，只有這次多出且沒有依據的才移除或先問，既有規則被改動或遺失時回報。目前階段 7 只寫「any extra rule is removed」，照做會刪除新專案既有的原則。在 `tests/unit/test_sdd_rebuild_skill.py` 加入內容檢查 per FR-017、SC-008 (partial)
- [X] T059 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 讓舊專案含有檔名不是有效 UTF-8 的檔案或資料夾時，`check`、`files`、`show`、`save` 仍輸出一個 UTF-8 JSON 物件：這些路徑不可當成可讀檔案或 `evidence`，歸入既有的排除類別（例如 `ignored`）並計入 `skipped`，輸出中的路徑（含 `secret_files`、`irregular`）都能以 UTF-8 編碼；目前 `files` 在 `dumps` 以 `UnicodeEncodeError` 中斷，沒有 JSON 也沒有 `reason`。在 `tests/unit/test_sdd_rebuild_scan.py` 加入測試（有 git 與沒有 git；平台無法建立這種檔名時略過） per contracts/cli.md 共同規則、FR-001 (partial)
- [X] T060 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 的 `file_category` 於開檔前確認對象（符號連結則為其目標）是一般檔案，FIFO、socket、裝置檔等歸為 `ignored` 且不開啟；目前沒有 git 的舊專案含 FIFO 時，`files` 會在 `open` 一直等待而不結束。在 `tests/unit/test_sdd_rebuild_scan.py` 加入測試（平台不支援 `os.mkfifo` 時略過） per FR-008、FR-020 (partial)
- [X] T061 在 `home/skills/sdd-rebuild/SKILL.md` 說明 `save --refresh-source` 的用途與時機：`check` 回報 `source_changed` 且仍在 `deciding` 時，維護者同意後用它重取快照，重讀有變動的文件，並把受影響項目的決定改回 `null` 重新請維護者決定；確認後不可使用，改以原快照繼續，或在尚未產生任何文件時經維護者同意退回 `deciding`（`frozen` 的處理說明一併補上）。目前只在參數清單列出這個選項。在 `tests/unit/test_sdd_rebuild_skill.py` 加入內容檢查 per data-model.md 狀態轉換、FR-022 (partial)
- [X] T062 在 `home/skills/sdd-rebuild/SKILL.md` 階段 7 明寫 constitution 也以決定的語言產生（預設繁體中文、規範詞保留英文；新專案既有文件使用其他語言時沿用），並在階段 6 確認前決定 `language`；目前只有階段 8 對 spec 有此規定。在 `tests/unit/test_sdd_rebuild_skill.py` 加入內容檢查 per FR-024 (partial)

---

## Phase 12: Convergence

- [X] T063 在 `home/skills/sdd-rebuild/scripts/sdd_rebuild.py` 補完 T059 未涵蓋的路徑，讓所有指令遇到不是有效 UTF-8 的名稱時仍輸出一個 UTF-8 JSON 物件：`read_documents` 遇到名稱不是有效 UTF-8 的 `specs/<資料夾>/spec.md` 時不列為正規文件，改以可編碼的路徑列入 `irregular`（`why` 用既有的 `encoding`）；`show` 的路徑參數與 `--old` 不是有效 UTF-8 時以既有的 `reason` 拒絕，輸出中的路徑與 `error` 都能編碼。目前 `check`、`files`（含 `specs/002-\xff/spec.md` 的舊專案，有 git 與沒有 git 皆然）、`show` 與 `check --old` 在 `dumps` 以 `UnicodeEncodeError` 中斷，沒有 JSON 也沒有 `reason`。在 `tests/unit/test_sdd_rebuild_scan.py` 加入測試（平台無法建立這種檔名時略過） per contracts/cli.md 共同規則、FR-001、T059 (partial)
