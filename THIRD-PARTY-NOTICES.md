# 第三方來源與授權

## jf open 粉圓 2.1

- 專案：https://github.com/justfont/open-huninn-font
- 官方介紹：https://justfont.com/huninn/
- 固定提交：`98d53b3dac1730889edf548359c326c53624fa80`
- 固定版本授權原文：https://github.com/justfont/open-huninn-font/blob/98d53b3dac1730889edf548359c326c53624fa80/LICENSE
- 原始 TTF SHA-256：`9d5bf4932d31fe94c18cd8cfddc98bc1b14ce10f4e354c682179db290a99c825`
- 授權：SIL Open Font License 1.1
- 保留名稱：`open huninn`、`huninn`

伴旅圓體保留原字型著作權、設計者、授權與來源資訊，並改用「伴旅圓體／Delivlog Rounded」作為衍生字型主要名稱。
本專案由 Delivlog 獨立開發與維護，不是 justfont 官方版本，也不代表
justfont 對本衍生字型的推薦或背書。

粉圓的中文字形部分源自 Kosugi Maru；拉丁字形包含 Varela Round。其原始著作權與 `Varela`、`Varela Round` 保留名稱均保留於 `LICENSE` 及字型 metadata。

## OpenCC

- 專案：https://github.com/BYVoid/OpenCC
- 固定提交：`2904aa4dd06df17c538fbeae9f1efa14e25bb4a5`
- 版本：`1.4.1.dev25+g2904aa4`
- 授權：Apache License 2.0

本專案將該版 OpenCC 的 `s2tw`、`s2twp` 轉換鏈凍結為可稽核 TSV，依粉圓字形覆蓋範圍清理後，以兩階段 GSUB 嵌入字型。完整 Apache 2.0 文字在 `LICENSES/Apache-2.0.txt`；字典來源雜湊在 `rules/provenance.json`。

## Unicode 17.0 Unihan

- 資料來源：https://www.unicode.org/Public/17.0.0/ucd/Unihan.zip
- 固定版本：Unicode 17.0.0
- ZIP SHA-256：`f7a48b2b545acfaa77b2d607ae28747404ce02baefee16396c5d2d7a8ef34b5e`
- 使用檔案／屬性：`Unihan_Variants.txt`／`kTraditionalVariant`
- 擷取檔 SHA-256：`3f23cd71872633f3350875d25bd388e83b60fa71807634c9a600ec26f38a68ab`
- 授權：Unicode License v3（SPDX：`Unicode-3.0`）
- 授權檔 SHA-256：`23a0378bdfca56e6ad22147bdb90f5c7fca893bf3949678c51f3dafe7183d392`

本專案以該資料審核 `硷→鹼`、`埯→垵`、`吣→唚` 三項來源缺字但
粉圓已有台灣正體目標的直接映射；沒有把完整 Unihan 資料庫嵌入字型或
發行包。ZIP 與完整 Variants 檔是由 `scripts/fetch_sources.py` 依
`sources.lock.json` 外部重抓、逐一驗雜湊的本機輸入；coverage 報告會
綁定兩者，但 evidence ZIP 明確不封裝它們。發行包只保留可重算所需的
source lock、擷取程式、衍生精簡政策及完整
`LICENSES/Unicode-3.0.txt`。

## OpenCC Font Generator／繁媛明朝技術方法

- OpenCC Font Generator：https://github.com/ayaka14732/OpenCCFontGenerator
- 參考提交：`16c223f7bcaf9d4a9a8e8d5c8e7519931b0c1e5b`
- 技術說明：https://ayaka.shn.hk/s2tfont/hant/

伴旅圓體參考其公開說明，確認可以用 OpenType GSUB 在不改寫底層
Unicode 的情況下顯示簡轉繁結果；建置程式為本專案以 FontTools
獨立實作，沒有複製其程式或字形。現行版本不把整個詞組壓成單一
ligature，而以兩階段 contextual substitution 保留逐字來源 cluster。

## 修改摘要

- 以目標繁體字形的複合引用補上簡體輸入碼位，並對少數缺少中間字形、
  但已有人工審核正體目標的常見輸入建立受保護的直接映射。
- 保留原始目標 glyph 別名，讓 identity／blocker 詞組能輸出原字，不受 cmap 後備映射污染。
- 納入 OpenCC 生成的區域詞彙保護規則與台灣區域詞彙反向來源。
- 以兩階段 contextual substitution 重現 OpenCC 分詞與台灣用語流程，
  並以零寬透明 glyph 保存詞組邊界與減字來源位置。
- 將相同轉換管線註冊為 required `rclt`、相容 `liga` 與標準 `trad`，
  避免非零字距停用可選 ligature 時遺失簡轉繁。
- 正規化 18 個上游 POJ glyph 名稱中的非標準連字號；輪廓、metrics、
  Unicode cmap 與 OpenType 參照保持不變。
- 將 S2T lookup 排在原字型 Latin ligature 之前，避免輸入序列先被其他 ligature 改寫。
- 移除修改後已失效的 DSIG，更新名稱、版本、code page 與最大上下文
  metadata；垂直 metrics 保持與 jf open 粉圓 2.1 完全相同。
