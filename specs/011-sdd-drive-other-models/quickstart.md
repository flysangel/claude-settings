# Quickstart: 驗證 sdd-drive 使用其他模型

介面見 [contracts/cli.md](./contracts/cli.md)、[contracts/skill.md](./contracts/skill.md)，資料見 [data-model.md](./data-model.md)。

## 自動測試

在 repo 根目錄執行，兩個平台寫法相同：

```text
uv run --with pytest pytest
```

只跑本功能：

```text
uv run --with pytest pytest tests/unit/test_sdd_drive_external.py tests/unit/test_sdd_drive.py tests/unit/test_sdd_drive_batches.py tests/unit/test_sdd_drive_skill.py tests/unit/test_sdd_models.py
```

預期全部通過。這些測試使用假的 `claude`、`agy` 與 `copilot`，以及暫存的使用者目錄與本機 repo，不會用掉額度。

## 人工驗收

前置：已部署 `home/`；至少一個 `agy` 或 `copilot` 已登入，並以 `/sdd-models` 設定。準備一個可以外傳的小專案，有一份只含機械性工作的 spec，
tasks.md 有 3 個改不同檔案的 `[P]` 任務、2 個改同一檔案的 `[P]` 任務與 2 個依序任務。
第 1、3、4 項會用掉其他工具的額度。每個工具各做一次第 1 項，並在 Windows 重複第 1、2 項。

| # | 步驟 | 預期 |
|---|---|---|
| 1 | `/sdd-drive` | 開始時列出模型與「沒有被排除」；implement 由設定的模型完成，沒有 Claude 的 implement；`[P]` 任務同時執行，改同一檔案的兩個不在同一批；每批列出任務、上限、剩餘用量、工具與模型 |
| 2 | 對照第 1 項當時的 `agy usage` 與 `git log --stat` | 剩餘用量相符（`copilot` 註明查不到，上限 2）；implement 的 commit 都由 driver 建立，在 spec 的分支上；`warnings` 為空 |
| 3 | 登出優先的工具，對新的 spec 執行 | 回報它不能用與原因；由下一個模型或 Claude 接手；失敗次數是 0；已勾選的任務沒有重做 |
| 4 | 讓一個 `[P]` 任務必定失敗後執行，再執行一次 | 同批其他任務保留並勾選；流程停止並列出兩者；第二次由 Claude 接手 |
| 5 | `/sdd-models exclude` 後執行 | 說明專案被排除；全部由 Claude 執行 |
| 6 | 移開設定檔後執行 | 說明沒有設定；與原本的用法相同 |
| 7 | 把設定檔的 `schema` 改成 `99` 後執行 | 停止，請你執行 `/sdd-models`；沒有開子 session |

第 3 項若被判為做失敗，或第 1 項出現 `no-start`、`no-work`，請保留回報中的 `detail`，並據此調整 [research.md](./research.md) 的 D5、D7 或 D8。
