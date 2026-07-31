# 競品與上游問題相容帳

<!-- release-consistency:competitor-updated-date -->
更新日期：2026-07-31
<!-- /release-consistency -->

<!-- release-consistency:competitor-case-count -->
這份文件把 103 個公開競品與 OpenCC 的已知問題轉成可重跑的發布證據。

`tests/competitor_incidents.tsv` 內的案例會由 `scripts/test_fonts.py`
同時走預設相容路徑與 `trad` 路徑；任一案例回歸即阻止發布。
<!-- /release-consistency -->

## 已納入自動回歸

- OpenCC
  [#1467](https://github.com/BYVoid/OpenCC/issues/1467)：
  「互聯網絡」「快閃記憶體」的重複與殘字。
- OpenCC
  [#1304](https://github.com/BYVoid/OpenCC/issues/1304)：
  「是只有」把副詞誤作量詞。
- OpenCC
  [#1277](https://github.com/BYVoid/OpenCC/issues/1277)：
  「一隻隻／只要」、引號及「當當／噹噹」語境。
- OpenCC
  [#586](https://github.com/BYVoid/OpenCC/issues/586)：
  「前頭發生」被誤切成「前頭髮生」。
- OpenCC
  [#984](https://github.com/BYVoid/OpenCC/issues/984)：
  「清水一沖」被誤作衝撞。
- OpenCC
  [#949](https://github.com/BYVoid/OpenCC/issues/949)：
  「刮除／颳風」語境。
- OpenCC
  [#1313](https://github.com/BYVoid/OpenCC/issues/1313)：
  程序、文件、設置、運行、支持、社區，以及相關科技詞與一般詞的
  正反語境。
- 獅尾繁中黑體
  [#2](https://github.com/max32002/swei-fan-sans/issues/2)：
  「旋轉」錯誤映射。

### 2026-07 已合併上游修正

本輪直接依 OpenCC 已合併 PR 的測試表或字典 diff 補入代表案例：

- [#1075](https://github.com/BYVoid/OpenCC/pull/1075) 的
  「幾萬／千／百里」，以及
  [#1079](https://github.com/BYVoid/OpenCC/pull/1079) 的專名、干／乾／幹、
  余／餘與毀／譭語境。
- [#1090](https://github.com/BYVoid/OpenCC/pull/1090) 的「控制台」、
  [#1094](https://github.com/BYVoid/OpenCC/pull/1094) 的「倒霉」、
  [#1096](https://github.com/BYVoid/OpenCC/pull/1096) 的「星露谷物語」與
  [#1097](https://github.com/BYVoid/OpenCC/pull/1097) 的「文本」。
- [#1100](https://github.com/BYVoid/OpenCC/pull/1100) 的
  「移動資料／行動數據／大數據」、
  [#1122](https://github.com/BYVoid/OpenCC/pull/1122) 的
  「背包／揹包袱」與
  [#1123](https://github.com/BYVoid/OpenCC/pull/1123) 的「念佛」。
- [#1140](https://github.com/BYVoid/OpenCC/pull/1140) 的
  「加氫精製、煉鋼、沒乾淨、岩手縣、鏟斗」代表案例。
- [#1162](https://github.com/BYVoid/OpenCC/pull/1162) 的議決「通過」、
  [#1171](https://github.com/BYVoid/OpenCC/pull/1171) 的法律程序、
  [#1181](https://github.com/BYVoid/OpenCC/pull/1181) 與
  [#1191](https://github.com/BYVoid/OpenCC/pull/1191) 的乙太網路複合詞，
  以及 [#1189](https://github.com/BYVoid/OpenCC/pull/1189) 的「拉鏈」。
- [#1405](https://github.com/BYVoid/OpenCC/pull/1405) 的
  「托／託」語義分流，以及
  [#1410](https://github.com/BYVoid/OpenCC/pull/1410) 最終確認的
  「黃粱美夢」。[#1408](https://github.com/BYVoid/OpenCC/pull/1408)
  是被 #1410 取代的中間拼法，因此不把舊結果做成硬性回歸。
- 「芯片面積」採直接修正與測試來源
  [773a9e1](https://github.com/BYVoid/OpenCC/commit/773a9e11d049590db0e6384b964ea915d64b627e)；
  [#1365](https://github.com/BYVoid/OpenCC/pull/1365) 與
  [#1369](https://github.com/BYVoid/OpenCC/pull/1369) 的 diff 並不支援這項
  宣稱，故未錯引。

### 仍 open 的 OpenCC 問題稽核

- [#1253](https://github.com/BYVoid/OpenCC/issues/1253)：
  已把「泄水、泄柳、泄瀉、排泄、泄沓、瓦斯外泄」與
  「洩洪、發洩情緒、機密外洩」做成正反成對回歸，沒有全域翻轉泄／洩。
- [#1252](https://github.com/BYVoid/OpenCC/issues/1252)：
  已把「波稜、菠稜菜」與「棱登、焦棱、撲棱、刺棱」及兩個音譯
  地名做成正反成對回歸，沒有改動棱／稜的全域預設。
- [#1174](https://github.com/BYVoid/OpenCC/issues/1174)：
  BNF、CNF、DNF、程式設計範式與範式轉移均保留「範式」，已鎖定。
- [#890](https://github.com/BYVoid/OpenCC/issues/890)：
  「100 人參加」不再變成「人蔘加」，已鎖定。
- [#805](https://github.com/BYVoid/OpenCC/issues/805)：
  「同日回應、中文採訪、七奈米製程」及兩個製造「自製」語境均已鎖定。
- [#475](https://github.com/BYVoid/OpenCC/issues/475)：
  「正則表達式 → 正規表示式」已鎖定。
- [#257](https://github.com/BYVoid/OpenCC/issues/257)：
  原始完整例句中的副詞「只有」已鎖定。
- [#591](https://github.com/BYVoid/OpenCC/issues/591)、
  [#587](https://github.com/BYVoid/OpenCC/issues/587) 與
  [#581](https://github.com/BYVoid/OpenCC/issues/581)：
  「子丑寅卯、挽髮、則是只能」均以完整語境鎖定。
- [#573](https://github.com/BYVoid/OpenCC/issues/573)：
  老／大鬥士與老／大鬥師四個原始案例均已鎖定。
- [#907](https://github.com/BYVoid/OpenCC/issues/907)：
  「攻打＋印度」的跨詞邊界已以完整詞組保護，仍保留一般
  「打印 → 列印」轉換。

每一條規則都至少包含一個應區域化的科技／介面語境，或一個不得過度
轉換的一般語境。這個語料是永久最低標準，不代表已涵蓋所有自然語言。

## 伴旅已避開的競品架構問題

- 獅尾繁中黑體使用 cmap 映射，作者也明確說明無法處理一對多與歧義字；
  伴旅以兩階段 contextual GSUB 處理詞組與語境。
- 繁媛黑體的公開版本採整詞 ligature／multiple substitution；伴旅保留每個
  來源字的 cluster，避免整句折成單一游標位置。
- TCFontCreator 的公開回報包含缺字、日文映射遺失、變動字型與標點位置
  等問題；伴旅用凍結來源、可重現建置、OTS、CoreText、DirectWrite 與
  Chromium 閘門避免相同類型的無證據發布。

## 仍屬已知限制

下列項目不能宣稱已解決，發布說明必須保留：

### 已取得單一預期的公開案例

本輪稽核中能由原 issue 得到明確單一預期、且屬簡轉繁方向的案例，
都已進入 `tests/competitor_incidents.tsv`。若未來上游新增反例，必須先補
正反語境與來源，再調整規則；不以全域單字替換換取表面通過率。

### 不適合做成單一 S2T 硬性預期

- [#963](https://github.com/BYVoid/OpenCC/issues/963) 是「作者 著／睡著」
  的繁轉簡問題；伴旅只做簡轉繁，不能拿反向案例宣稱解決。
- [#909](https://github.com/BYVoid/OpenCC/issues/909) 討論的是 OpenCC 標準繁體
  與地區異體的政策邊界；伴旅目標明確是台灣 TWP，不能把「群／羣、
  台／臺」壓成跨地區唯一答案。
- [#905](https://github.com/BYVoid/OpenCC/issues/905) 與
  [#901](https://github.com/BYVoid/OpenCC/issues/901) 主要是 TS／中國大陸
  模式的反向規則；不納入伴旅 S2T 發布通過率。

1. **跨 shaping run 詞組**

   Chromium 會把 `U盘`、`B超`、`PN结`、`SQL注入攻击` 的 Latin 與 Han
   拆成不同 shaping run。OpenType contextual substitution 不能跨 run；
   瀏覽器報告將此列為 diagnostic、非假裝通過。
2. **字距與增減字詞**

   必要 contextual feature 可防止非零字距關閉簡轉繁；但當目標字數改變
   時，CSS 字距依來源 cluster 套用，與真正改寫 Unicode 後的字距可能有
   可計算的小幅差異。
3. **底層文字仍是簡體**

   字體只改變 glyph。複製、搜尋、SRT 匯出與無障礙文字仍是原始簡體。
4. **粉圓缺字**

   可直接落到既有正體字形的常見字會由人工規則補救；缺少正體目標輪廓
   的字仍可能觸發系統 fallback。
5. **應用程式實證**

   macOS／Windows 的剪映與 CapCut 矩陣，必須以最終 TTF 雜湊各自留下
   字體搜尋、換行、逐字動畫與匯出證據。

## 發布判定

「規則數很多」或「與 OpenCC 一致」都不是最高品質證明。穩定版至少要
同時滿足：

- 競品事件語料零失敗；
- 凍結 OpenCC 與規則互動測試零失敗；
- OTS、FontBakery baseline、CoreText、DirectWrite、Chromium 閘門通過；
- 最終 TTF 可重現且與所有報告雜湊綁定；
- 人工相容矩陣對最終雜湊完成。
