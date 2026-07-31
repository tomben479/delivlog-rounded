# 發布檢查表

自動化檢查全部通過仍不等於剪映實機相容。建立穩定版 tag 前，維護者必須完成下列項目並在 Release notes 記錄版本、日期及結果。

## 自動化閘門

<!-- release-consistency:checklist-release-python -->
- [ ] Linux／Windows／macOS Python 3.12.10 可從固定來源重建。
<!-- /release-consistency -->
- [ ] CI 依賴以雜湊鎖定，且 GitHub Actions 使用完整 commit SHA。
- [ ] `dist/` 的 TTF 集合精確等於 `build.lock.json`，沒有舊版或額外字型。
<!-- release-consistency:checklist-regression-counts -->
- [ ] HarfBuzz 完整詞庫、484 條人工覆寫、188 組語意案例、
  103 個競品事件案例、單字與
  逐 cluster 回歸通過。
<!-- /release-consistency -->
- [ ] GB2312 的 7,445 個輸入已由正式 coverage 閘門重算；6 項受審直接
  映射在 required `rclt`、`liga`、`trad` 共 18 條路徑全數通過，沒有
  `pending_rebuild`；6,763 個漢字逐一走 required shaping，沒有 cmap
  宣稱存在但輸出 GID 0、零寬或空輪廓的假覆蓋，剩餘漢字與非漢缺口均
  逐項列帳。報告綁定正式 TTF、執行期工具、稽核程式、build/source
  lock、粉圓、政策、規則與 Unicode 授權 SHA-256。
<!-- release-consistency:checklist-stage-shadows -->
- [ ] Stage-shadow 結構閘門由目前規則重新推導；沒有未分類、過期、
  觸發集合／輸出漂移或仍標記為 `review` 的項目；236 項分類全部有
  明確預期與理由。
<!-- /release-consistency -->
<!-- release-consistency:checklist-stage-overlaps -->
- [ ] 跨階段接縫閘門包含 123 條 family policy（34 條 `protect`、
  89 條 `accept-boundary`）與 10 個精確例外；396 條衍生橋接已由當下
  規則重算。兩字以上接縫的未分類數為 0，單字接縫另留 diagnostic。
<!-- /release-consistency -->
- [ ] 固定規則 fuzz 10,000 組，以及同提交 OpenCC 獨立對照 10,000 組，合計 20,000 組；兩份報告皆無失敗、無跳過。
- [ ] macOS CoreText glyph、cluster、glyph 65535 與斷行回歸通過。
- [ ] Windows DirectWrite 的 required `rclt`、`liga`／`trad` glyph 與逐字
  cluster 回歸通過。
<!-- release-consistency:checklist-browser-cases -->
- [ ] Chromium 的必要 `rclt`、`liga`／`trad`、零字距／2px 字距、
  raster、寬度、換行、逐字 Range 與 required conversion 回歸通過；
  54 組 release gate 與 12 組跨 Latin／Han shaping-run 診斷結果須留在
  報告。
<!-- /release-consistency -->
- [ ] 正式 TTF 通過 OpenType Sanitizer。
- [ ] FontBakery 離線檢查沒有未列入政策的 FAIL／WARN；所有列入政策的 finding payload 指紋與版本化 baseline 完全相同，工具版本與 lockfile 一致。
- [ ] `Delivlog Rounded`、`伴旅圓體` 與簡中本地化名稱 `伴旅圆体` 均已重新查詢公開字型名稱資料庫；固定信心級距皆為零，服務商標旗標為 false。這不是商標或法律意見。
- [ ] 連續建置兩次的 TTF SHA-256 完全相同。
- [ ] 使用者安裝 ZIP 只含單一正式 TTF 與必要授權／說明；完整 evidence
  ZIP 保存來源、規則、兩份 CI workflow、測試程式與報告。兩個 ZIP 內的
  `MANIFEST.json` 都記錄 release tag、對應 Git commit 與全部成員；
  `CHECKSUMS-SHA256.txt` 涵蓋除自身外的每個成員，ZIP 外另保留
  `.zip.sha256`。
- [ ] `release/SHA256SUMS` 精確涵蓋裸 TTF、兩個 ZIP 與
  `reports/release-report.json`；上述檔案以明列路徑上傳，不使用可能夾帶
  舊檔的廣泛 glob。發布前 remote peeled tag 必須等於 `GITHUB_SHA`，
  `gh release create` 使用 `--verify-tag`。
- [ ] 所有非生成封裝輸入都與 tag 所指的 `HEAD:path` 位元一致；來源清單
  從 HEAD tree 取得，不信任可含 staged 變更的 Git index。固定下載的粉圓
  另由 `sources.lock.json` SHA-256 驗證。公開倉庫稽核同時要求 index、
  working tree 與未追蹤非忽略檔完全乾淨，拒絕本機模組遮蔽、憑證、
  絕對使用者路徑與不可攜檔名。
- [ ] 使用者安裝 ZIP 可在固定輸入下跨執行重現；evidence ZIP 含作業系統、
  編譯器、瀏覽器截圖與 OpenCC runtime 雜湊，只宣稱「相同 payload 的
  deterministic container」，不冒充跨 runner 位元一致。
- [ ] 封裝器已再次執行 strict stage-shadow 閘門，且 evidence ZIP 包含
  coverage 通過報告、精簡政策、Unicode License v3、source lock、下載／
  安全擷取程式、稽核程式、分類表、競品事件語料及實際規則；完整
  Unihan ZIP／Variants fetched inputs 已驗 report binding 但明確排除於
  payload，且可依 lock 重抓重算。封裝器已核對報告內 TTF
  hash／size／glyph count 與 `build.lock.json` 完全一致。

## 剪映／CapCut 實機矩陣

每個平台使用 `tests/capcut_s2t_fixture.srt` 一次涵蓋既有主案例、
OpenCC 公開錯例、增減字詞、引號、缺字直轉與 Latin／Han 診斷。

| 平台 | 一般字幕 | 自動換行 | 逐字動畫 | 匯出影片 | 結果／版本 |
| --- | --- | --- | --- | --- | --- |
| macOS 剪映 | [ ] | [ ] | [ ] | [ ] | |
| macOS CapCut | [ ] | [ ] | [ ] | [ ] | |
| Windows 剪映 | [ ] | [ ] | [ ] | [ ] | |
| Windows CapCut | [ ] | [ ] | [ ] | [ ] | |

`reports/manual-compatibility-report.json` 的 `platform_matrix` 是發布判定的
權威資料，不以本表的人工勾選取代。矩陣必須恰好包含
`macos-jianying`、`macos-capcut`、`windows-jianying`、
`windows-capcut` 四列；每列分別記錄字型發現、台灣用語、語境與換行、
影片匯出及逐字動畫結果。已通過的列必須保存 OS／應用程式版本與架構，
並以 `evidence_ids` 連到目前版本及正式字型 SHA-256 的非歷史證據；
Stable 的每列證據必須合計涵蓋該列全部必要項目。

Release Candidate 可用剪映／CapCut 編輯器內的目前版本截圖，證明字型搜尋
與套用、台灣用語轉換及語境／自動換行；證據必須綁定版本、正式字型
SHA-256、平台與對應檢查項目。若影片匯出或逐字動畫匯出受會員資格／付費牆
限制，可在 RC 記為 `blocked`（尚未執行則為 `pending`），不冒充通過，也不
阻擋其餘三項形成 `partial_pass`。每個宣告 `passed` 的全域或平台項目都
必須由目前版本證據涵蓋；任何已知 `failed` 都會阻擋 RC。Stable 仍要求四個
平台的五項檢查全部 `passed`，且各平台都有涵蓋五項的目前版本證據。

目前待驗狀態與未完成項目見
[`reports/manual-compatibility-report.json`](../reports/manual-compatibility-report.json)。
公開倉庫不保存維護者本機的歷史畫面；只有可用於發布判定的目前版本證據
才會隨對應 Release 封裝。

## 專業排版煙霧測試

| 引擎／應用程式 | `liga` | `trad` | 斷行 | 結果／版本 |
| --- | --- | --- | --- | --- |
| CoreText | [x] | [x] | [x] | GitHub Actions 原生閘門 |
| DirectWrite | [ ] | [ ] | [ ] | GitHub Actions 原生閘門 |
| Chromium | [x] | [x] | [x] | 54 組零／非零字距 release gate＋12 組跨 script diagnostic |
| Electron | [ ] | [ ] | [ ] | |
| Adobe Premiere／After Effects | [ ] | [ ] | [ ] | |

## 發布判定

- Release Candidate：自動化閘門全部通過，且至少一個必要實機項目通過，並有綁定目前版本與正式字型雜湊的非歷史證據，才可讓外部使用者開始實測；受會員牆限制的匯出項目可記為 `blocked`／`pending`。
- Stable：自動化閘門及四個剪映／CapCut 平台列全部通過，DirectWrite 與至少一個 Chromium／Adobe 路徑通過。
- 任一平台出現錯字、遺失 glyph、整詞 cluster 合併、異常斷行或崩潰時，不得建立 Stable tag。
