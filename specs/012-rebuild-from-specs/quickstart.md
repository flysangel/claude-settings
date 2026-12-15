# Quickstart: 驗證 sdd-rebuild

指令與欄位見 [contracts/cli.md](./contracts/cli.md) 與 [data-model.md](./data-model.md)。

## 自動測試

在 repo 根目錄，Linux 與 Windows 相同：

```text
uv run --with pytest pytest
```

預期：全部通過（只在特定平台或 CI 執行的測試可被略過）。合併前兩個平台的 CI 都要通過。

## 人工驗收的準備

- 部署這個分支的 `home/`（在 repo 根目錄執行 `uv run tools/deploy.py`）。
- 建立空的新專案，`git init` 後執行 `/sdd-init`。
- 舊專案一律使用可丟棄的副本，執行前在舊專案以外的位置存下它的檔案清單與雜湊，結束後比對。

## 情境

| # | 操作 | 預期 | 對應 |
|---|---|---|---|
| 1 | 舊專案有 constitution 與 3 份 spec（編號與相依順序不同）；全部保留並確認 | 產生 1 份 constitution 與 3 份 spec，內容一致、依相依順序編號；沒有 plan、tasks、程式碼與 `.sdd-rebuild/`；最後提示 `/sdd-drive` 並停止 | US1、SC-003–SC-005、SC-009 |
| 2 | 情境 1 呈現摘要後、確認前檢查新專案 | constitution 與 `specs/` 沒有異動，只有 `.specify/sdd-rebuild/` | SC-002 |
| 3 | 舊專案只有程式碼、沒有 Spec Kit，其中一個檔案含假的機密 | 每項需求附依據或標為待確認，疑點另列；假機密不出現；舊專案沒有被導入 Spec Kit | US2、SC-006、SC-007 |
| 4 | 舊專案有一個功能有 spec、另一個只有程式碼 | 摘要標明各自來源；有 spec 的以 spec 為準 | US2 |
| 5 | 舊專案有 4 個功能：捨棄 1、合併 2、修改 1 | 產生 2 份 spec，內容符合決定 | US3 |
| 6 | 情境 5 中提出一個全新需求 | 不納入，說明之後用 `/sdd-grill` | FR-012 |
| 7 | 第一份 spec 產生後中斷，再執行 `/sdd-rebuild` | 從第二份接續，第一份不重複產生 | FR-022 |
| 8 | 新專案已有 constitution 與一份 spec | 只提出差異；既有檔案不變 | SC-008 |
| 9 | 舊專案留有 `.sdd-export/` 與 `.sdd-rebuild/lineage.json` | 開始時提醒不再使用；兩者不變 | FR-019 |
| 10 | 分別給：沒有路徑、不存在的路徑、檔案、新專案自己、兩個路徑 | 依序：請你提供、回報並停止（三種）、請你選一個；都不產生文件 | FR-001、FR-020 |
| 11 | 在已部署舊版的機器重新部署 | `~/.claude/skills/sdd-export` 消失，`sdd-rebuild` 存在；README 與全域 CLAUDE.md 不提 `/sdd-export` | US4、SC-010 |

每個情境結束後，舊專案的檔案清單與雜湊都必須與開始前相同（SC-001）。
