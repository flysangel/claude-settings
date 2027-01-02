# Contract: sdd_drive.py 的指令介面

取代 [019 的 cli.md](../../019-sdd-drive-slim/contracts/cli.md) 與 [020](../../020-sdd-skills-agy/spec.md) 之後的介面；沒有提到的規定不變。資料格式見 [data-model.md](../data-model.md)。

```text
uv run <skill>/scripts/sdd_drive.py status
uv run <skill>/scripts/sdd_drive.py start   --spec <dir> --phase plan|tasks|implement|check --agent claude|agy
                                            [--ignore-checklists]
uv run <skill>/scripts/sdd_drive.py finish  --id <n> --status completed|failed --summary <text>
                                            [--convergence converged|tasks-appended]
                                            [--kind <kind> --step <text> --failure-reason <text>] [--tasks <ids>]
uv run <skill>/scripts/sdd_drive.py abandon --id <n>
uv run <skill>/scripts/sdd_drive.py test    --spec <dir> --agent claude|agy
```

`keep-plan`、`clear`、`--model`、`--reason` 移除，使用時得到 `usage`。

## 共通

- 輸出的 `reason` 現在只用於拒絕或失敗的原因，並與 `error` 同時出現。
- 腳本不載入其他 skill 的檔案。

## 結束碼與 `reason`

移除 `dependency`、`plan-input`、`plan-input-invalid`；`secret` 也移除（`start` 已沒有自由文字）。其他不變。
`start` 的檢查順序：用法 → 前置條件 → `locked` → `step-open` → `not-next` → `dirty` → `checklists-open` → `branch-diverged`。
任何拒絕都不寫入紀錄，也不切換分支。

`state-unreadable` 的 `error` 要說明：確認沒有步驟在執行後，由維護者刪除 `.specify/sdd-drive/`；每份 spec 會再測試與檢查一次。

## 輸出的變更

| 指令 | 移除 | 其他 |
|---|---|---|
| `status` | `plan_inputs`、`specs[].baseline`、`next.hints`；`open_step` 與 `last_attempt` 的 `model`、`reason` | `next.action` 是 `step-open`、`start`、`test`、`none` 之一 |
| `start` | `model`、`reason`、`plan_input` | |
| `finish`、`abandon` | `model`、`reason`、`plan_input` | 驗收見下 |
| `test` | | 不變 |

## 驗收

`problems` 的代碼與條件都不變，只有一處例外：check 步驟改動本 spec 的 `decisions.md` 時，

- 不列入 `check-touched-files` 的檔案；
- 「沒有漏做卻多了 commit」只在 `decisions.md` 的內容也沒有變時才判為 `check-touched-files`。

其他檔案同時被改動時照樣判為失敗；`decisions.md` 有未提交的變更時照樣是 `uncommitted`。
沒有 `decisions.md` 或它的內容不合格式都不影響驗收。

## 工作說明（`brief.md`）

019 的第 1 到 8 項不變，另外：

1. **plan**：`specs/<dir>/plan-input.md` 是一般檔案時才有 `## Input for the plan` 一節，內容不變；不因該檔的格式而異。不提到 `decisions.md`。
2. **implement**：有 `## Decisions of your own` 一節，要求：
   - 遇到 spec、plan、tasks 與 constitution 都沒有規定、換一個人做可能選不一樣的地方時，在做出決定的當下記入 `specs/<dir>/decisions.md`，然後繼續，不詢問；
   - 只有一種合理做法、照專案慣例、文件已規定的不記；
   - 只寫實際比較過的做法，沒有就照實寫明，不事後補上；
   - 七個類別與其意義，不確定時取較前面的；同一決定影響多個檔案記一項；
   - 唯一可行的做法會違反 spec 或 constitution 時不記，停止並以 `requirements` 回報失敗；
   - 已有的項目保留，新的接在後面；結束時一項都沒有就寫明沒有，不湊數；
   - 隨任務提交，包含回報失敗時；非 git 專案不提提交；
   - 在這個步驟，這類決定的理由只寫在這裡；
   - [decisions.md](./decisions.md) 的格式。
3. **implement 的平行任務**：subagent 不寫 `decisions.md`，在回報中附上每個這類決定的規定內容；由執行者在接受該任務時記入。
4. **tasks、check**：不提到這份紀錄。
