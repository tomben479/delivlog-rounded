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
  <a href="#三步一起出發">🚀 安裝使用</a>
  &nbsp;·&nbsp;
  <a href="#站在開源字體的肩膀上">🌱 來源與授權</a>
</p>

---

## 把簡體字幕，帶回台灣的語感

剪映／CapCut 的自動字幕常輸出簡體字與中國用語。逐句改字很慢，也容易
動到已經排好的時間軸。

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

涵蓋 2,580 條簡轉繁單字規則，讓簡體輸入有可靠的繁體字形後備。

### 🟣 02｜再看前後文

用 49,487 條辨義與分詞規則處理「后／後、发／發／髮、干／乾／幹」
等一簡多繁情境，不是無腦逐字替換。

### 🟢 03｜最後說台灣話

加入 773 條台灣用語詞組與人工語意覆寫，將「软件、视频、鼠标、内存」
顯示為「軟體、影片、滑鼠、記憶體」。

## 三步一起出發

1. 到[伴旅圓體網站](https://font.delivlog.com/)下載
   `DelivlogRoundedS2T-Regular.ttf`。
2. 完全結束剪映／CapCut，再用 macOS「字體簿」或 Windows 字型安裝介面
   安裝 TTF。
3. 重新開啟軟體，在本機／系統字型中搜尋對應名稱：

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

| 驗證 | 結果 |
| --- | --- |
| HarfBuzz 字形與來源 cluster 回歸 | **104,938 組通過** |
| 凍結規則 fuzz | **10,000 組通過** |
| 指定 OpenCC commit 獨立對照 | **10,000 組通過** |
| Chromium `liga`／`trad` 像素、寬度、換行與 Range | **16 組通過** |
| macOS CoreText 語境、cluster、換行與無效 glyph 防護 | **39 組通過** |
| OpenType Sanitizer | **通過** |
| 可重現建置 | **兩次 TTF SHA-256 完全相同** |

正式字體 SHA-256：

```text
873c5ad765c00b16aa6c6a15c3b6594f7b80713bb06aa9e1bb95c74f3b7d4c1b
```

## 站在開源字體的肩膀上

伴旅圓體以
[jf open 粉圓 2.1](https://github.com/justfont/open-huninn-font/releases/tag/v2.1)
為字形基礎，並使用
[OpenCC](https://github.com/BYVoid/OpenCC)
的公開轉換資料建立可稽核規則。

- 粉圓、Kosugi Maru 與 Varela Round 的著作權、設計者、授權與保留名稱，
  都保留在字體 metadata 與 [`LICENSE`](LICENSE)。
- 上游保留名稱 `open huninn`、`huninn`、`Varela`、`Varela Round`
  沒有被用作本衍生字型的主要名稱。
- 伴旅圓體仍以 **SIL Open Font License 1.1** 發布；OpenCC 衍生映射資料
  依 **Apache License 2.0** 提供。
- 完整來源版本、提交與雜湊見
  [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)。

> [!NOTE]
> 伴旅圓體由 Delivlog 獨立開發與維護，不是 justfont 官方版本，
> 也不代表 justfont 對本衍生字型的推薦或背書。

使用本字體製作影片、圖片、字幕燒錄或商業作品，不會要求作品本身改用 OFL。

<details>
<summary><strong>🔎 查看重要限制</strong></summary>

- 剪映相容模式依賴 OpenType `liga`；支援專業 OpenType 控制的應用程式
  也可直接啟用 `trad`。
- 兩個功能都停用時，單字後備映射仍會顯示多數繁體字，但上下文歧義與
  台灣用語可能失效。
- 少數會增減字數的台灣用語必須共享來源 cluster，或以合法的零寬 glyph
  保存來源位置；這是字數改變時的資料模型限制。
- 詞庫不能解決句子本身的語意歧義，也不會修正語音辨識錯字。
- 原粉圓未收錄的目標字形無法憑映射產生；完整清單在
  `rules/*/unsupported-*.tsv`。
- 本字體是簡體字幕的顯示轉換工具，不建議用來排版本來就是繁體的長文。

</details>

<details>
<summary><strong>🧰 從原始碼重建</strong></summary>

一般開發需求為 Python 3.10 以上；官方可重現發布使用 Python 3.12、
fonttools 4.60.2 與 uharfbuzz 0.51.7，輸出雜湊鎖定於
`build.lock.json`。

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --require-hashes -r requirements.lock.txt
python3 scripts/fetch_sources.py
python3 scripts/build_fonts.py
python3 scripts/test_fonts.py
```

發布維護者應再安裝 `requirements-dev.lock.txt`，並依序執行可重現建置、
OpenCC、Chromium、原生引擎與品質閘門。完整命令見
[`Makefile`](Makefile) 與 [`.github/workflows`](.github/workflows)。

`scripts/generate_rules.py` 只在維護者更新 OpenCC 時使用；一般建置直接
使用已提交、可稽核的 `rules/`，不需要安裝 OpenCC。

</details>

<details>
<summary><strong>🚦 GitHub Release 狀態</strong></summary>

原始碼與自動化驗證已公開。正式 GitHub Release 仍刻意保留：

- `v1.0.0-rc.1` 前，最終鎖定 TTF 必須補上目前版本的剪映／CapCut
  實機證據。
- Stable `v1.0.0` 前，必須完成 macOS／Windows 的剪映與 CapCut
  平台矩陣，以及原生 DirectWrite 實跑。
- 會員牆阻擋的影片匯出與逐字動畫會如實標為 `blocked`，不冒充通過。

目前權威狀態見
[`reports/manual-compatibility-report.json`](reports/manual-compatibility-report.json)
與 [`docs/RELEASE_CHECKLIST.md`](docs/RELEASE_CHECKLIST.md)。

</details>

---

<p align="center">
  <strong>讓每一段字幕，都有一位懂台灣用語的旅伴。</strong><br>
  © 2026 Delivlog contributors · SIL Open Font License 1.1
</p>
