# Quickstart: 驗證 sdd-models

## 自動測試

在 repo 根目錄執行，兩個平台寫法相同：

```text
uv run --with pytest pytest
```

只跑本功能：`uv run --with pytest pytest tests/unit/test_sdd_models.py tests/unit/test_sdd_models_skill.py`。
預期全部通過。測試使用假的工具與暫存的使用者目錄，不需要網路，也不會用掉額度。

## 人工驗收

前置：已部署本 repo 的 `home/`，至少一個 `agy` 或 `copilot` 已安裝並登入。第 1、2、4 項會用掉少量額度。
每個工具、每個平台至少各做一次第 1 項。設定檔的格式見 [data-model.md](./data-model.md)。

| # | 步驟 | 預期 |
|---|---|---|
| 1 | `/sdd-models`，挑選一個能用的模型並同意測試 | 挑選前說明程式碼會傳給廠商；測試前說明會用掉額度；設定檔只有這個模型 |
| 2 | 再次執行，挑選兩個能用的模型並調整順序，另在 Other 輸入一個不存在的模型 | 先顯示目前設定；設定檔依順序只有兩個能用的；回報不存在的是 `unknown-model` |
| 3 | 再次執行，在確認測試時取消 | 設定檔內容不變 |
| 4 | 登出一個工具後只挑選它 | 在時限內失敗並回報原因；設定檔不變；沒有代為登入 |
| 5 | 在專案執行 `/sdd-models exclude`，再到它的 worktree 與另一個專案執行 `/sdd-models` | 專案與 worktree 顯示被排除；另一個專案沒有 |
| 6 | 在第 5 項的專案執行 `/sdd-models include` | 先確認再取消；恢復為可使用 |
| 7 | 把設定檔移開，在原位放一個內容為 `{}` 的檔案，再執行 | 停止並回報；檔案不變 |
| 8 | 在沒有 `agy` 與 `copilot` 的機器上執行 | 說明 `/sdd-drive` 會全用 Claude；不安裝工具 |
