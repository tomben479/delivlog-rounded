<p align="center">
  <img
    src="docs/assets/github/cover.png"
    width="100%"
    alt="伴旅圓體：剪映字幕簡轉繁的台灣旅伴"
  >
</p>

<h1 align="center">伴旅圓體</h1>

<p align="center">
  <strong>剪映字幕簡轉繁的台灣旅伴</strong><br>
  不改字幕內容，只要套用字體，就能把簡體字幕顯示成台灣繁體字形與常用詞。
</p>

<p align="center">
  <a href="https://font.delivlog.com/"><strong>🌈 線上試打與免費下載</strong></a>
  &nbsp;·&nbsp;
  <a href="https://font.delivlog.com/jianying-subtitles-traditional-chinese/">🎬 剪映教學</a>
  &nbsp;·&nbsp;
  <a href="https://font.delivlog.com/install/">🚀 安裝使用</a>
  &nbsp;·&nbsp;
  <a href="https://font.delivlog.com/quality-and-limitations/">🔎 品質與限制</a>
</p>

---

## 把簡體字幕，帶回台灣的語感

如果你的剪映／CapCut 版本或辨識設定輸出簡體字與中國用語，逐句改字很慢，
也容易動到已經排好的時間軸。

伴旅圓體把轉換規則放進字體裡：底層字幕與時間碼保持不動，畫面則以
台灣使用者熟悉的方式呈現。

| 剪映輸入 | 套用伴旅圓體後 |
| --- | --- |
| 软件和视频 | **軟體和影片** |
| 鼠标内存硬盘 | **滑鼠記憶體硬碟** |
| 傅里叶和方便面 | **傅立葉和泡麵** |
| 太后的头发很干燥 | **太后的頭髮很乾燥** |

## 一套字體，三層照顧

### 🟡 01｜先把字換對

<!-- release-consistency:readme-stage1-characters -->
涵蓋 2,580 條簡轉繁單字規則，讓簡體輸入有可靠的繁體字形後備。
<!-- /release-consistency -->

### 🟣 02｜再看前後文

<!-- release-consistency:readme-stage1-phrases -->
用 49,530 條辨義與分詞規則處理「后／後、发／發／髮、干／乾／幹」
等一簡多繁情境，不是無腦逐字替換。
<!-- /release-consistency -->

### 🟢 03｜最後說台灣話

<!-- release-consistency:readme-regional-overrides -->
加入 811 條台灣用語詞組與 484 條人工語意覆寫，將「软件、视频、鼠标、
内存」顯示為「軟體、影片、滑鼠、記憶體」；另由受審政策自動生成
396 條跨階段橋接，避免長詞分界吃掉後段台灣用語。
<!-- /release-consistency -->

## 三步一起出發

1. 到[伴旅圓體網站](https://font.delivlog.com/)下載
   `DelivlogRoundedS2T-Regular.ttf`。
2. 完全結束剪映／CapCut，再用 macOS「字體簿」或 Windows 字型安裝介面
   安裝 TTF。
3. 重新開啟軟體，在本機／系統字型中搜尋對應名稱；目前剪映 10.9.0
   的實測流程是在輸入「伴旅圓體」後按 Enter，字體才會顯示或套用：

| 介面語言 | 字體名稱 |
| --- | --- |
| 繁體中文 | **伴旅圓體** |
| 简体中文 | **伴旅圆体** |
| English | **Delivlog Rounded** |

安裝後可用「太后的头发很干燥、软件和视频」做一次顯示測試。

> [!IMPORTANT]
> 伴旅圓體改變的是畫面上的字形，不會改寫底層 Unicode。複製字幕、
> 搜尋文字或匯出 SRT 時，仍可能得到原始簡體內容。

## 為什麼只有一套

我們不再把「純轉字形」和「台灣用語」拆成兩個難以辨識的版本。
同一個 TTF 同時服務簡體輸入使用者、剪映自動字幕與兩岸不同介面語言；
選一次字體，就完成字形、語境與台灣用語三層顯示轉換。

## 放心使用前，我們做了什麼

<!-- release-consistency:readme-regression-coverage -->
| 驗證 | 結果 |
| --- | --- |
| HarfBuzz 字形與來源 cluster 回歸 | **160,224 條全數通過**：53,408 組邏輯案例分別走 `rclt`、`liga`、`trad` 三條路徑；含 484 條人工覆寫、188 組語意案例與 103 個公開競品事件 |
| GB2312 與常見簡體輸入覆蓋 | 精確盤點 7,445 個 GB2312 輸入；6,763 個漢字逐一走 required shaping 並拒絕空輪廓假覆蓋；6 項受審直接映射須在 `rclt`、`liga`、`trad` 共 18 條路徑全數通過。剩餘缺口逐字列帳，不宣稱 100% 輪廓覆蓋 |
| 凍結規則 fuzz | **10,000 組通過** |
| 指定 OpenCC commit 獨立對照 | **10,000 組通過** |
| Chromium required `rclt`、`liga`／`trad` 的像素、寬度、換行與 Range | **54 組 release gate＋12 組跨 Latin／Han diagnostic**；候選字體鎖定後重跑 |
| macOS CoreText 語境、cluster、換行與無效 glyph 防護 | 納入自動閘門；候選字體鎖定後重跑 |
| OpenType Sanitizer | 納入自動閘門；候選字體鎖定後重跑 |
| 可重現建置 | 候選字體須連續建置兩次，且 TTF SHA-256 完全相同 |
<!-- /release-consistency -->

<!-- release-consistency:readme-stage-overlaps -->
跨階段接縫另有獨立政策：兩字以上 1,395 個候選已全數判定，其中
468 個保護、927 個保留原分詞、0 個未分類；396 條橋接由政策自動生成。
<!-- /release-consistency -->

> [!NOTE]
> **候選 TTF SHA-256：**
> `bfb0d91063c25d51dce531fa2c6b981af388f0f83bb7f5e5a3ee9b086173c766`。
> GitHub Release、網站下載檔與本頁只接受這個鎖定雜湊；若任何建置輸入
> 改變，必須重新建置、驗證並更新，不沿用舊候選結果。

## 站在開源字體的肩膀上

伴旅圓體以
[jf open 粉圓 2.1](https://github.com/justfont/open-huninn-font/releases/tag/v2.1)
為字形基礎，並使用
[OpenCC](https://github.com/BYVoid/OpenCC)
的公開轉換資料建立可稽核規則；少量來源缺字的正體對應另依
[Unicode 17.0 Unihan](https://www.unicode.org/versions/Unicode17.0.0/)
審核。

- jf open 粉圓、Kosugi Maru 與 Varela Round 的著作權、設計者與授權，
  以及各自適用的保留名稱，都保留在字體 metadata 與
  [`LICENSE`](LICENSE)。
- 上游保留名稱 `open huninn`、`huninn`、`Varela`、`Varela Round`
  沒有被用作本衍生字型的主要名稱。
- 伴旅圓體仍以 **SIL Open Font License 1.1** 發布；OpenCC 衍生映射資料
  依 **Apache License 2.0** 提供，Unihan 衍生對應依
  **Unicode License v3** 提供。
- 完整來源版本、提交與雜湊見
  [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)；Unicode 完整授權
  見 [`LICENSES/Unicode-3.0.txt`](LICENSES/Unicode-3.0.txt)。

> [!NOTE]
> 伴旅圓體由 Delivlog 獨立開發與維護，不是 justfont 官方版本，
> 也不代表 justfont 對本衍生字型的推薦或背書。

使用本字體製作影片、圖片、字幕燒錄或商業作品，不會要求作品本身改用 OFL。

<details>
<summary><strong>🔎 查看重要限制</strong></summary>

- 完整轉換管線放在所有 language system 的 required OpenType `rclt`；
  同時保留剪映相容入口 `liga` 與標準入口 `trad`，三條路徑執行同一套
  可重複套用的規則。
- 不執行 required OpenType feature 的排版引擎只能使用單字後備映射，
  上下文歧義與台灣用語可能失效；實際支援程度以平台實機矩陣為準。
- 少數會增減字數的台灣用語必須共享來源 cluster，或以合法的零寬 glyph
  保存來源位置；這是字數改變時的資料模型限制。
- 詞庫不能解決句子本身的語意歧義，也不會修正語音辨識錯字。
- 原粉圓未收錄的目標字形無法憑映射產生；完整清單在
  `rules/*/unsupported-*.tsv`。
- 本字體是簡體字幕的顯示轉換工具，不建議用來排版本來就是繁體的長文。

</details>

<details>
<summary><strong>🧰 從原始碼重建</strong></summary>

<!-- release-consistency:readme-release-python -->
一般開發需求為 Python 3.10 以上；官方可重現發布使用 Python 3.12.10、
fonttools 4.60.2 與 uharfbuzz 0.51.7，輸出雜湊鎖定於
`build.lock.json`。
<!-- /release-consistency -->

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --require-hashes -r requirements.lock.txt
python3 scripts/fetch_sources.py
python3 scripts/build_fonts.py
python3 scripts/test_fonts.py
python3 scripts/audit_input_coverage.py
```

`fetch_sources.py` 會依 `sources.lock.json` 驗證粉圓、Unicode 17
Unihan ZIP，並只安全擷取指定的 `Unihan_Variants.txt`。這兩個完整
Unihan fetched inputs 僅留在本機且不進發行包；evidence ZIP 保留
source lock、擷取程式、精簡政策與 Unicode 授權，足以重新抓取及重算。

發布維護者應再安裝 `requirements-dev.lock.txt`，並依序執行可重現建置、
OpenCC、Chromium、原生引擎與品質閘門。完整命令見
[`Makefile`](Makefile) 與 [`.github/workflows`](.github/workflows)。

`scripts/generate_rules.py` 只在維護者更新 OpenCC 時使用；一般建置直接
使用已提交、可稽核的 `rules/`，不需要安裝 OpenCC。

</details>

<details>
<summary><strong>🚦 GitHub Release 狀態</strong></summary>

原始碼與自動化驗證已公開。正式 GitHub Release 仍刻意保留：

<!-- release-consistency:readme-release-version -->
- `v1.1.0-rc.1` 前，最終鎖定 TTF 必須補上目前版本的剪映／CapCut
  實機證據。
- Stable `v1.1.0` 前，必須完成 macOS／Windows 的剪映與 CapCut
  平台矩陣，以及原生 DirectWrite 實跑。
- 會員牆阻擋的影片匯出與逐字動畫會如實標為 `blocked`，不冒充通過。
<!-- /release-consistency -->

目前權威狀態見
[`reports/manual-compatibility-report.json`](reports/manual-compatibility-report.json)
與 [`docs/RELEASE_CHECKLIST.md`](docs/RELEASE_CHECKLIST.md)。

</details>

---

<p align="center">
  <strong>讓每一段字幕，都有一位懂台灣用語的旅伴。</strong><br>
  © 2026 Delivlog contributors · SIL Open Font License 1.1
</p>
