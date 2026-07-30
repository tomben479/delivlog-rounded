# 技術設計

## 為什麼不能只改 cmap

簡體「发」可能對應「發」或「髮」，「后」可能對應「后」或「後」。若只將一個 Unicode 碼位固定指向一個繁體 glyph，就無法依詞義選字。

伴旅圓體以 cmap 提供停用 OpenType 功能時的單字後備顯示；正常排版則把已凍結的 OpenCC 規則編譯成標準 OpenType GSUB。剪映相容入口為預設啟用的 `liga`，語意正確的標準入口為 `trad`；兩者執行相同管線。

公開產物只有 `DelivlogRoundedS2T-Regular.ttf`。同一份 TTF 的 Windows
name records 依介面語系提供繁中「伴旅圓體」、簡中「伴旅圆体」與英文
「Delivlog Rounded」，不是三個版本或三個安裝家族。

## 為什麼是兩階段，而不是一張大表

OpenCC 的 `s2twp` 先做簡體詞組分段與通用繁體轉換，再做台灣字形及台灣用語轉換。把最終輸出直接攤成單一詞組表，會遺失第一階段的分段資訊，讓第二階段錯誤跨界匹配。

例如 `窗口杯盏` 的第一階段會把 `口杯` 視為一段，因此台灣用語規則不應跨過該段把 `窗口` 變成 `視窗`。本專案的 GSUB 流程依序為：

1. 少數缺少 OpenCC 中間字形的來源詞，先以 contextual substitution 轉成受保護的最終 glyph。
2. 第一階段來源詞組以 contextual substitution 逐字轉換，並在段落前後插入零寬邊界。
3. 未命中詞組的來源 wrapper 執行通用繁體單字替換。
4. 第二階段台灣詞組以 contextual substitution 逐字轉換；人工語意覆寫在這一層具有最高優先權。
5. 執行台灣字形的單字替換。
6. 將受保護的最終 glyph 還原為粉圓 canonical glyph。

這六個主要 lookup 放在 `liga` 與 `trad` feature 中；`liga` 之後仍會執行粉圓原有的 Latin ligature。GSUB 另宣告 `hani` script，以及 `ZHS`／`ZHT` language system。

contextual substitution 不會像 Ligature substitution 把整個詞壓成同一個 cluster。等長詞組的每個輸出 glyph 保留對應來源索引；增字詞把新增 glyph 掛在相鄰來源索引，減字詞則留下零寬占位。CoreText 與 HarfBuzz 測試會拒絕遺失、倒序或合併來源 cluster。

邊界 glyph 是空輪廓、advance width 為 0 的合法 TrueType glyph，會刻意留在塑形結果中。它只阻止第二階段跨越 OpenCC 第一階段分詞，不妨礙詞內逐字斷行。空的 MultipleSubst sequence 在 CoreText 可能產生 glyph 65535，因此不使用刪除式替換。

## 為什麼來源 glyph 需要獨立名稱

假設 cmap 已把「恒」後備顯示成「恆」，詞組「恒生」卻需要輸出原字「恒生」。若詞組輸出再次查詢修改後 cmap，便會錯誤得到「恆生」。

建置時會：

- 保存原粉圓的 canonical glyph map。
- 為簡體輸入建立 `s2t_in_XXXXXX` 複合 glyph，只負責接收來源碼位。
- 詞組輸出永遠參照未修改的 canonical glyph。

因此 identity／blocker 詞組不會受到單字後備映射污染。關閉 `liga` 時，來源 wrapper 自身仍引用對應的最終單字字形。

## 規則與 glyph 預算

第一階段保留 49,487 條 OpenCC 詞組，沒有使用只在孤立測試成立的精簡表。舊版每條詞組需要一個暫存 glyph，曾逼近 TrueType 的 65,535 glyph 上限；目前 contextual 架構只為來源字建立可共用 wrapper。

| 公開字體 | 第一階段詞組 | 台灣用語與人工覆寫 | 最終 glyph | 上限餘量 |
| --- | ---: | ---: | ---: | ---: |
| 伴旅圓體 | 49,487 | 773＋87 | 約 17,900 | 超過 47,000 |

後續詞庫更新仍必須檢查 `reports/build-report.json`，但目前已有足夠空間加入缺字、語意規則與未來 OpenCC 更新。

## 驗證層級

- `scripts/test_fonts.py`：metadata、`liga`／`trad`、`hani`、GSUB lookup 順序、每一來源 cluster、單字規則、官方詞組與正反語意語料回歸。
- `scripts/audit_frozen_context.py`：以固定種子對凍結規則產生 10,000 組多詞連接句，要求全部完成且不得跳過；報告綁定正式 TTF、build/source lock、規則 provenance、所有實際讀取的 TSV、稽核程式與其直接依賴 SHA-256。
- `scripts/audit_against_opencc.py`：先驗證 OpenCC 完整提交、乾淨來源樹、CLI 版本、來源字典、執行期設定與字典雜湊，再以固定種子產生 10,000 組互異的多詞連接句，逐 glyph 與每個來源 cluster 對照正式 TTF；87 條人工語意規則另行逐條測試及列帳。報告同時綁定 `build.lock.json`、正式 TTF 與稽核程式 SHA-256。
- `scripts/run_opencc_gate.py`：依 `sources.lock.json` 從固定 commit 與對應基準 tag 建立全新 OpenCC 來源樹，以 bundled dependencies 建置後執行上述來源驗證稽核；一般 CI 與 Release CI 都會重跑，不沿用靜態通過宣告。報告保存該次實際執行檔與函式庫雜湊；編譯器／linker 的平台 metadata 可能使這兩個 runtime artifact 雜湊隨 runner 改變，這是 evidence run provenance，不是正式 TTF 可重現性宣告的一部分。
- `tests/coretext_check.swift`：使用 macOS CoreText 載入實際 TTF，拒絕 glyph 65535、未展開的暫存 glyph、遺失 cluster 或不同於原粉圓的建議斷行。
- `tests/directwrite_check.cpp`：在 Windows 以原生 DirectWrite 載入未安裝的正式 TTF，分別啟用 `liga`／`trad`，逐 glyph 對照目標繁體字並拒絕來源 cluster 合併。
- `tests/browser_check.html`：在 Chromium 將正式 TTF 嵌入 SVG，對 `liga`／`trad` 輸出做逐像素目標比較，並檢查 DOM 寬度、換行、逐字 Range 與功能關閉負控制。
- `scripts/finalize_engine_report.py`：把每份原生引擎報告綁定到 `build.lock.json`、正式 TTF 與產生該報告的測試程式 SHA-256。

## 可重現性

- 上游字型 URL、提交與 SHA-256 在 `sources.lock.json`。
- OpenCC 字典提交與每個來源檔 SHA-256 在 `rules/provenance.json`。
- Python 直接與間接依賴版本、可接受的套件檔 SHA-256 在 `requirements*.lock.txt`；CI 使用 `--require-hashes`。
- OTS 與 FontBakery 的實際版本會再與 lockfile 比對；FontBakery 主閘門使用 `--skip-network`，避免 PyPI 或第三方名稱查詢服務中斷改變離線建置結果。
- 一般建置只讀取已提交的 TSV，不受日後 OpenCC 更新影響。
- `head.modified` 與版本字串固定；相同依賴可產生位元一致的 TTF。
- GitHub Actions 以完整 commit SHA 固定，Release 必須等待 Linux、CoreText 與 DirectWrite 三個 job 全部通過。
