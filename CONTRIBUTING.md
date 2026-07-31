# 貢獻指南

歡迎回報簡繁轉換、缺字、字形或應用程式相容性問題。

Issue 請盡量提供：

- 使用的伴旅圓體檔案版本與 SHA-256。
- 原始簡體文字。
- 目前顯示結果與預期結果。
- 使用的作業系統、軟體名稱與版本。
- 問題是否只在逐字動畫、卡拉 OK 或局部樣式時出現。

若提交規則修改，請同時：

1. 說明規則來源與台灣用語依據。
2. 更新 `rules/` 或維護者規則生成流程。
3. 執行 `python3 scripts/build_fonts.py`。
4. 執行完整 `python3 scripts/test_fonts.py`。
5. 若涉及語意覆寫，在 `tests/semantic_cases.tsv` 增加有分類與理由的
   正反語境；若形成跨階段接縫，並更新 `tests/stage_overlap_cases.tsv`
   後執行
   `python3 scripts/audit_stage_overlaps.py --fail-on-unclassified-multichar`。
6. 執行 `python3 scripts/audit_frozen_context.py`。
7. 執行 `python3 scripts/run_opencc_gate.py`，從固定 commit 建置 OpenCC 並完成來源驗證版 10,000 組獨立語境稽核。
8. 以 `python3 -m pip install --require-hashes -r requirements-dev.lock.txt` 安裝發布依賴，再執行 `python3 scripts/quality_gate.py`。
9. 在 macOS 執行 `make test-coretext`。
10. 安裝可用的 Chrome／Chromium 後執行 `make test-browser`。
11. 由 GitHub Actions 的 Windows runner 編譯並執行原生 DirectWrite 閘門。

建立發布提交後，另執行
`python3 scripts/audit_public_repo.py --tree HEAD --require-worktree-match`；
若 index、working tree、未追蹤檔或隱私掃描任一不乾淨，不得建立 tag。

請勿直接修改 `dist/*.ttf` 而不更新可重建來源。

調整 `requirements*.txt` 時，請以 Python 3.12.10 與 `pip-tools 7.5.2`
重新產生對應的 `requirements*.lock.txt`（開啟
`--generate-hashes --strip-extras`），並在全新虛擬環境用
`pip install --require-hashes` 驗證。
