# 發布檢查表

自動化檢查全部通過仍不等於剪映實機相容。建立穩定版 tag 前，維護者必須完成下列項目並在 Release notes 記錄版本、日期及結果。

## 自動化閘門

- [ ] Linux／Windows／macOS Python 3.12 可從固定來源重建。
- [ ] CI 依賴以雜湊鎖定，且 GitHub Actions 使用完整 commit SHA。
- [ ] `dist/` 的 TTF 集合精確等於 `build.lock.json`，沒有舊版或額外字型。
- [ ] HarfBuzz 完整詞庫、人工覆寫、單字與逐 cluster 回歸通過。
- [ ] 固定規則 fuzz 10,000 組，以及同提交 OpenCC 獨立對照 10,000 組，合計 20,000 組；兩份報告皆無失敗、無跳過。
- [ ] macOS CoreText glyph、cluster、glyph 65535 與斷行回歸通過。
- [ ] Windows DirectWrite 的 `liga`／`trad` glyph 與逐字 cluster 回歸通過。
- [ ] Chromium 的 `liga`／`trad` raster、寬度、換行、逐字 Range 與負控制回歸通過。
- [ ] 正式 TTF 通過 OpenType Sanitizer。
- [ ] FontBakery 離線檢查沒有未列入政策的 FAIL／WARN；所有列入政策的 finding payload 指紋與版本化 baseline 完全相同，工具版本與 lockfile 一致。
- [ ] `Delivlog Rounded`、`伴旅圓體` 與簡中本地化名稱 `伴旅圆体` 均已重新查詢公開字型名稱資料庫；固定信心級距皆為零，服務商標旗標為 false。這不是商標或法律意見。
- [ ] 連續建置兩次的 TTF SHA-256 完全相同。
- [ ] 使用者安裝 ZIP 只含單一正式 TTF 與必要授權／說明；完整 evidence ZIP 保存來源、規則、測試程式與報告。兩個 ZIP 內的 `MANIFEST.json` 都列出全部成員，`CHECKSUMS-SHA256.txt` 涵蓋除自身外的每個成員，ZIP 外另有可直接驗證的 `.zip.sha256`。

## 剪映／CapCut 實機矩陣

每個平台至少測試「太后的头发很干燥、软件和视频、全国不分区代表、程序修宪、鼠标内存硬盘」。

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
| Chromium | [x] | [x] | [x] | GitHub Actions 16 組 raster／DOM／Range 與負控制 |
| Electron | [ ] | [ ] | [ ] | |
| Adobe Premiere／After Effects | [ ] | [ ] | [ ] | |

## 發布判定

- Release Candidate：自動化閘門全部通過，且至少一個必要實機項目通過，並有綁定目前版本與正式字型雜湊的非歷史證據，才可讓外部使用者開始實測；受會員牆限制的匯出項目可記為 `blocked`／`pending`。
- Stable：自動化閘門及四個剪映／CapCut 平台列全部通過，DirectWrite 與至少一個 Chromium／Adobe 路徑通過。
- 任一平台出現錯字、遺失 glyph、整詞 cluster 合併、異常斷行或崩潰時，不得建立 Stable tag。
