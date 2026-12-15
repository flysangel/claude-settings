# Quickstart: 驗證 sdd-drive 使用其他模型

## 自動測試

在 repo 根目錄執行，兩個平台寫法相同：

```text
uv run --with pytest pytest
```

只跑本功能：

```text
uv run --with pytest pytest tests/unit/test_sdd_drive_external.py tests/unit/test_sdd_drive.py tests/unit/test_sdd_drive_skill.py tests/unit/test_sdd_models.py
```

預期全部通過。這些測試使用假的 `claude`、`agy` 與 `copilot`，以及暫存的使用者目錄與本機 repo，不會用掉額度。

## 人工驗收

前置：已部署 `home/`；至少一個 `agy` 或 `copilot` 已登入，並以 `/sdd-models` 設定。準備一個可以外傳的小專案，有一份只含機械性工作的 spec。
第 1 至 3 項會用掉額度。每個工具各做一次第 1 項。

| # | 步驟 | 預期 |
|---|---|---|
| 1 | `/sdd-drive` | 開始時列出模型與「沒有被排除」；implement 由設定的模型完成；其他階段由 Claude 執行；回報有工具、模型與理由 |
| 2 | 登出優先的工具，對新的 spec 執行 | 回報它不能用與原因；由下一個模型或 Claude 接手；失敗次數是 0 |
| 3 | 額度即將用完時執行（有機會再做） | 已勾選的任務沒有重做；不算失敗 |
| 4 | `/sdd-models exclude` 後執行 | 說明專案被排除；全部由 Claude 執行 |
| 5 | 移開設定檔後執行 | 說明沒有設定；與原本的用法相同 |
| 6 | 把設定檔的 `schema` 改成 `99` 後執行 | 停止，請你執行 `/sdd-models`；沒有開子 session |

第 2 項若被判為做失敗，或第 1 項是 `no-work`，請保留回報中的 `detail`，並據此調整 [research.md](./research.md) 的 D4 或 D5。
