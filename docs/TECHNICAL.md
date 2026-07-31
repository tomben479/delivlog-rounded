# 技術設計

## 為什麼不能只改 cmap

簡體「发」可能對應「發」或「髮」，「后」可能對應「后」或「後」。若只將一個 Unicode 碼位固定指向一個繁體 glyph，就無法依詞義選字。

伴旅圓體以 cmap 提供單字後備顯示，並把已凍結的 OpenCC 規則編譯成
標準 OpenType GSUB。完整轉換管線放在必要 contextual alternates
`rclt`，同時保留剪映舊相容入口 `liga` 與標準入口 `trad`。三者執行
相同、可重複套用而不改變結果的管線；即使應用程式因非零字距停用可選
ligature，必要轉換仍會執行。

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

這六個主要 lookup 放在必要 `rclt`、相容 `liga` 與標準 `trad`
feature 中；`liga` 之後仍會執行粉圓原有的 Latin ligature。所有
language system 的 required feature 都指向 `rclt`。GSUB 另宣告
`hani` script，以及 `ZHS`／`ZHT` language system。

contextual substitution 不會像 Ligature substitution 把整個詞壓成同一個 cluster。等長詞組的每個輸出 glyph 保留對應來源索引；增字詞把新增 glyph 掛在相鄰來源索引，減字詞則留下零寬占位。CoreText 與 HarfBuzz 測試會拒絕遺失、倒序或合併來源 cluster。

邊界 glyph 是空輪廓、advance width 為 0 的合法 TrueType glyph，會刻意留在塑形結果中。它只阻止第二階段跨越 OpenCC 第一階段分詞，不妨礙詞內逐字斷行。空的 MultipleSubst sequence 在 CoreText 可能產生 glyph 65535，因此不使用刪除式替換。

## 為什麼來源 glyph 需要獨立名稱

假設 cmap 已把「恒」後備顯示成「恆」，詞組「恒生」卻需要輸出原字「恒生」。若詞組輸出再次查詢修改後 cmap，便會錯誤得到「恆生」。

建置時會：

- 保存原粉圓的 canonical glyph map。
- 為簡體輸入建立 `s2t_in_XXXXXX` 複合 glyph，只負責接收來源碼位。
- 詞組輸出永遠參照未修改的 canonical glyph。

因此 identity／blocker 詞組不會受到單字後備映射污染。`liga` 與
`trad` 都關閉時，required `rclt` 仍會完成完整轉換。

## 規則與 glyph 預算

<!-- release-consistency:technical-rule-budget -->
第一階段保留 49,530 條 OpenCC 詞組，沒有使用只在孤立測試成立的精簡表。舊版每條詞組需要一個暫存 glyph，曾逼近 TrueType 的 65,535 glyph 上限；目前 contextual 架構只為來源字建立可共用 wrapper。

| 公開字體 | 第一階段詞組 | 台灣用語、人工覆寫與衍生橋接 | 最終 glyph | 上限餘量 |
| --- | ---: | ---: | ---: | ---: |
| 伴旅圓體 | 49,530 | 811＋484＋396 | 約 17,900 | 超過 47,000 |
<!-- /release-consistency -->

後續詞庫更新仍必須檢查 `reports/build-report.json`，但目前已有足夠空間加入缺字、語意規則與未來 OpenCC 更新。

## 驗證層級

<!-- release-consistency:technical-stage-shadows -->
- `scripts/audit_stage_shadows.py`：不建置字型，直接從當下 ST 長詞、TWP
  區域詞與人工覆寫推導可能繞過保守短詞的 stage shadow。每項都必須與
  `tests/stage_shadow_classifications.tsv` 的觸發來源及輸出完全一致；
  目前 236 項分類中，新增、過期或漂移都會失敗，CI／Release／封裝
  另要求零個 `review`。
<!-- /release-consistency -->
<!-- release-consistency:technical-stage-overlaps -->
- `scripts/audit_stage_overlaps.py`：以 1,220 個可達的完整 TWP 來源模式
  （另有 1 個無凍結簡體前像、明列為不可達）檢查 ST 長詞尾端與區域規則
  前端至少一字的嚴格部分重疊，先驗證轉成中間繁體後仍可跨界組詞，再只保留
  有／無第一階段邊界會改變第二階段輸出的結構候選。輸入檔 SHA、候選數
  與 canonical inventory SHA 依單字／兩字以上接縫分桶鎖在
  `tests/stage_overlap_baseline.json`。兩字以上共有 1,395 個候選：
  468 個採保護、927 個保留原分詞、0 個未分類；受審政策生成 396 條橋接。
  另有 35,386 個單字接縫保留為 diagnostic inventory，不把合成字串
  冒充自然語言結論。
  修復後已不再呈現差異的受保護候選仍留在基線列帳；已判定的自然語境
  另由 `tests/stage_overlap_cases.tsv` 與
  `tests/semantic_cases.tsv` 雙向核對。基線是漂移警報，不是未分類候選
  的正確性宣告。
<!-- /release-consistency -->
- `scripts/test_fonts.py`：metadata、必要 `rclt`、`liga`／`trad`、
  `hani`、GSUB lookup 順序、垂直 metrics 不變性、每一來源 cluster、
  單字規則、官方詞組、正反語意與公開競品事件語料回歸；每一規則都會
  分別走 required-only、`liga` 與 `trad` 三條路徑。
- `scripts/audit_input_coverage.py`：逐碼列舉 Python `gb2312` codec 的
  7,445 個字元；其中 6,763 個漢字逐一走 required shaping，只有輸出
  非 GID 0、具正 advance、非空 TrueType 輪廓且保留來源 cluster 才算
  支援，拒絕以 `.notdef`、零寬或空輪廓掩蓋缺字。受審的一對一直接映射必須
  同時滿足「來源不在固定粉圓、目標存在於固定粉圓、規則與政策一致」，
  並在 required `rclt`、`liga`、`trad` 三條塑形路徑輸出同一目標 glyph。
  不可退步基線同時涵蓋粉圓 cmap、凍結 stage／fallback 與所有人工
  override 的 GB 輸入字。報告綁定正式 TTF 與 glyph 數、執行期 Python／
  FontTools／uharfbuzz、稽核程式、`build.lock.json`、粉圓、政策、
  overrides、凍結缺字表、規則 provenance、source lock、Unihan ZIP、
  安全擷取的 `Unihan_Variants.txt` 及 Unicode 授權的路徑／大小／
  SHA-256；仍缺的漢字與非漢符號逐項列帳。
- `scripts/audit_frozen_context.py`：以固定種子對凍結規則產生 10,000 組多詞連接句，要求全部完成且不得跳過；報告綁定正式 TTF、build/source lock、規則 provenance、所有實際讀取的 TSV、稽核程式與其直接依賴 SHA-256。
<!-- release-consistency:technical-opencc-audit -->
- `scripts/audit_against_opencc.py`：先驗證 OpenCC 完整提交、乾淨來源樹、
  CLI 版本、來源字典、執行期設定與字典雜湊，再以固定種子產生
  10,000 組互異的多詞連接句，逐 glyph 與每個來源 cluster 對照正式
  TTF；484 條人工語意規則與 396 條衍生橋接另行逐條測試及列帳。報告同時綁定
  `build.lock.json`、正式 TTF、稽核程式與其直接依賴 SHA-256。
<!-- /release-consistency -->
- `scripts/run_opencc_gate.py`：依 `sources.lock.json` 從固定 commit 與對應基準 tag 建立全新 OpenCC 來源樹，以 bundled dependencies 建置後執行上述來源驗證稽核；一般 CI 與 Release CI 都會重跑，不沿用靜態通過宣告。報告保存該次實際執行檔與函式庫雜湊；編譯器／linker 的平台 metadata 可能使這兩個 runtime artifact 雜湊隨 runner 改變，這是 evidence run provenance，不是正式 TTF 可重現性宣告的一部分。
- `tests/coretext_check.swift`：使用 macOS CoreText 載入實際 TTF，拒絕 glyph 65535、未展開的暫存 glyph、遺失 cluster 或不同於原粉圓的建議斷行。
- `tests/directwrite_check.cpp`：在 Windows 以原生 DirectWrite 載入未安裝
  的正式 TTF，分別啟用 `liga`／`trad`，並在兩者明確關閉時驗證
  required `rclt`；逐 glyph 對照目標繁體字並拒絕來源 cluster 合併。
<!-- release-consistency:technical-browser-cases -->
- `tests/browser_check.html`：在 Chromium 將正式 TTF 嵌入 SVG，對
  `liga`／`trad` 的零字距及 2px 字距輸出檢查 glyph、DOM 寬度、換行、
  逐字 Range 與 required conversion。增減字詞依來源 cluster 的可計算
  字距差驗收；共 54 組 release gate，Latin／Han 跨 shaping-run 詞另列
  12 組 diagnostic，不冒充通過。
<!-- /release-consistency -->
- `tests/competitor_incidents.tsv`：將 OpenCC 與同類字體的公開回報轉成
  永久回歸語料；每列的 HTTPS 主來源、GitHub repository、issue／PR／
  commit 編號、事件 ID、分類與唯一輸入都會 fail-closed 驗證。詳細狀態
  見 `docs/COMPETITOR-INCIDENTS.md`。
- `scripts/finalize_engine_report.py`：把每份原生引擎報告綁定到 `build.lock.json`、正式 TTF 與產生該報告的測試程式 SHA-256。
- `scripts/package_release.py`：封裝前以 strict 模式重新執行 stage-shadow
  與兩字以上 stage-overlap 閘門，並拒絕 `planned`、待重建或未綁定正式
  TTF／目前輸入雜湊的
  coverage 報告；完整 evidence ZIP 同時保存稽核程式、coverage 政策、
  Unicode 授權、source lock、兩份 CI workflow、下載／安全擷取程式、
  分類表、競品事件語料及推導所用規則。非生成檔必須與 tag 所指 HEAD
  blob 位元一致；manifest 另綁定 tag 與完整 Git commit。完整 Unihan ZIP
  與 Variants 檔只作已驗雜湊的外部
  fetched inputs，不進發行包；可依 lock 重抓並重算，避免違反第三方資料
  的封裝邊界。外部 `SHA256SUMS` 同時涵蓋裸 TTF、兩個 ZIP 與
  release report。封裝只允許 tag 指向的乾淨 HEAD：index、working tree
  與未追蹤非忽略檔任一不一致都會失敗，避免本機檔案或同名模組混入。

## 可重現性

- 上游字型及 Unicode 17.0 Unihan 的 URL、版本／提交與 SHA-256 在
  `sources.lock.json`。
<!-- release-consistency:technical-opencc-pin -->
- OpenCC 字典提交 `2904aa4dd06df17c538fbeae9f1efa14e25bb4a5`
  與每個來源檔 SHA-256 在 `rules/provenance.json`。
<!-- /release-consistency -->
- Python 直接與間接依賴版本、可接受的套件檔 SHA-256 在 `requirements*.lock.txt`；CI 使用 `--require-hashes`。
<!-- release-consistency:technical-release-python -->
- 官方發布直譯器固定為 `.python-version` 與 `build.lock.json` 同時指定的
  Python 3.12.10；三個作業系統的 CI 都讀取同一版本檔，不追隨新的
  3.12 patch release。
<!-- /release-consistency -->
- OTS 與 FontBakery 的實際版本會再與 lockfile 比對；FontBakery 主閘門使用 `--skip-network`，避免 PyPI 或第三方名稱查詢服務中斷改變離線建置結果。粉圓體上游既有 finding，以及完整 GSUB 詞庫帶來的檔案大小與 input-wrapper 原字形不可直接到達警告，都保留在報告並以完整 payload 指紋鎖定；不是只依檢查名稱放行。
- 一般建置只讀取已提交的 TSV，不受日後 OpenCC 更新影響。
- `head.modified` 與版本字串固定；相同依賴可產生位元一致的 TTF。
- 使用者安裝 ZIP 在固定輸入下可跨執行重現；包含平台、編譯器、OpenCC
  runtime 與瀏覽器證據的 evidence ZIP，只保證相同 payload 的容器位元
  穩定，不宣稱不同 runner 的 evidence payload 必然相同。
- GitHub Actions 以完整 commit SHA 固定，Release 必須等待 Linux、CoreText 與 DirectWrite 三個 job 全部通過。
