# 台灣語意規則政策

伴旅圓體以凍結的 OpenCC `s2twp` 結果為可重現基線，但不把「與 OpenCC 相同」視為台灣語意正確的充分條件。OpenCC 的區域詞彙規則可能在法律、政治、醫療、一般語境或專有名詞中過度轉換。

## 規則優先序

1. `rules/TWP/overrides.tsv`：伴旅人工審核規則。
2. 凍結的 OpenCC 台灣字詞規則。
3. 凍結的 OpenCC 通用簡轉繁詞組與單字規則。
4. 無規則時保留來源字形或交由後備字型。

人工規則使用「來源簡體文字、最終台灣繁體輸出」兩欄。建置器會自動推導第一階段通用繁體，將完整來源建立成受保護分詞，再於第二階段套用人工結果；因此較短的 OpenCC 規則不能覆蓋人工長詞。

## Stage-shadow 結構閘門

完整的 OpenCC 第一階段長詞會比其中較短的人工保守規則先命中；若長詞的
中間結果再被 TWP 轉換，就可能繞過原本的語意保護。為避免詞庫更新靜默
引入這類回歸，`scripts/audit_stage_shadows.py` 會直接從目前的 ST、TWP
與人工覆寫表推導所有 stage shadow。

每個 shadow 都必須在 `tests/stage_shadow_classifications.tsv` 精確記錄
觸發它的保守來源詞、決策、目前輸出與理由。新增未分類項目、刪除後留下的
過期分類、觸發詞集合改變或輸出改變都會失敗。一般人工審查可暫列
`review`；CI、Release 與封裝一律執行
`python scripts/audit_stage_shadows.py --fail-on-review`，因此正式產物只能
在所有項目均為 `allow` 時建立。

## 跨階段部分重疊閘門

Stage shadow 檢查的是「完整第一階段長詞包含較短人工規則」；另一種不同
風險發生在兩個詞只於接縫重疊。例如前一個 ST 長詞以「系统」結尾，後一個
人工規則以「系统进程」開頭，第一階段插入的邊界會使第二階段看不到完整的
「系統進程」。

`scripts/audit_stage_overlaps.py` 會從完整可達的凍結 TWP 詞彙、人工
覆寫與 live ST rules 重新推導這類項目。候選
必須同時符合：

1. ST 來源尾端與人工來源前端至少重疊一字，而且兩邊都仍有非重疊內容；
2. 經 ST 轉換後，接縫仍能組成該人工規則的完整中間繁體；
3. 加入橋接前，第二階段在「保留邊界」與「允許跨界組合」時的輸出確實
   不同；橋接修復後，受 `protect` 政策保護的候選仍留在基線列帳。

`tests/stage_overlap_baseline.json` 綁定推導輸入、候選數與 canonical
inventory SHA-256，並把單字接縫與兩字以上接縫分開鎖定；任何詞庫或
演算法漂移都必須重新檢視，不能只更新一個手寫總數。單字接縫雜訊較高，
但仍保留為 diagnostic inventory，不會因難以分類而從風險盤點消失。
這份基線只證明「風險集合沒有靜默改變」，不等於所有合成語境都已獲
語言學認可。

自然且已作決策的語境另列於 `tests/stage_overlap_cases.tsv`，決策只有
`protect`（跨界套用人工語意）與 `accept-boundary`（保留原分詞）；
每列必須同步存在於 `tests/semantic_cases.tsv` 並通過實際 production
reference。family policy 是未審合成語境的預設；精確案例代表更強的
自然語境證據，因此可以覆寫 family default。

<!-- release-consistency:semantic-stage-overlaps -->
目前 123 條 family policy 分成 34 條 `protect` 與 89 條
`accept-boundary`；其中混合語意 family 採保守邊界，只有 10 個已審
精確例外可以跨界保護。兩字以上 1,395 個候選的未分類數為 0。
<!-- /release-consistency -->

日常漂移檢查執行：

```sh
python scripts/audit_stage_overlaps.py --fail-on-unclassified-multichar
```

若要檢查是否已逐項完成所有候選的人工判定，另執行
`python scripts/audit_stage_overlaps.py --fail-on-unclassified`。未分類項
不是已證實錯字，但也不能拿 inventory 基線冒充語意正確證據。

## 收錄標準

- 必須修正可說明的語意或台灣慣用差異，不能只因個人字詞偏好而加入。
- 對同時具有一般與科技詞義的短詞，採保守的一般詞義作預設，再以較長
  的科技／介面語境轉成台灣術語。例如「文件」預設仍是文件，
  「字幕文件」才是字幕檔案。
- 若短詞本身的 OpenCC 輸出明顯不是自然台灣用語，可以修正短詞，並為另一個詞義補上較長規則。例如「奔馳」預設保留動詞，品牌語境使用「賓士汽車」。
- 每個規則的目標都必須能由基礎字型顯示。若來源簡體或 OpenCC 凍結中間
  目標不在粉圓，但人工目標字形存在，建置器可直接建立來源 cmap wrapper；
  例如 `叁 → 參` 的來源存在，但凍結中間目標 `叄` 缺字。
- 同一第一階段輸入不得有互相衝突的最終輸出。

## 發布閘門

- 所有人工規則必須通過 HarfBuzz 的 required-only、`liga` 與 `trad`
  三種入口。
- 高風險規則必須在 `tests/semantic_cases.tsv` 同時提供應轉與不應過轉的完整語境、分類及理由。
- 公開競品或 OpenCC issue 的已確認錯例必須加入
  `tests/competitor_incidents.tsv`，保留來源連結，並永久阻止回歸。
- Stage-shadow 閘門必須由當下規則重新推導且零個 `review`；不能以舊報告
  或手動宣告取代。
- 每個來源字的 cluster 必須保留；增字可共享相鄰 cluster，減字必須留下零寬占位。
- 官方詞庫回歸仍需通過；只有明列於人工覆寫表的來源可以刻意偏離 OpenCC。
- 隨機 OpenCC 上下文稽核會排除含人工覆寫的句子，並分開統計，不能把刻意差異誤報為引擎錯誤。
- Issue 或 Pull Request 必須提供原始簡體、目前輸出、建議輸出、使用語境及台灣用語依據。

## 已處理的高風險類型

- 法律與政治：「程序／程式」、「分區／分割區」。
- 軟體術語：「回呼、參數、處理程序、權限、網路卡、映像」。
- 一般語意與品牌：「奔馳／賓士、萬象／永珍、呼出／撥出」。
- 過度技術化：「程序／程式、文件／檔案、運行／執行、支持／支援、
  社區／社群、對象／物件、項目／專案、聲明／宣告」。
- 短詞保守預設：「擴展／擴充功能、進程／處理程序、全局／全域、鏡像／映像」只在較長科技語境轉成專業用語。

任何字型內轉換都無法理解完整世界知識或修正語音辨識錯字；最高規格的定義是有可稽核基線、保守覆寫、真實語料回歸及明確剩餘風險，而不是宣稱不存在歧義。

公開問題覆蓋與仍未解決的 shaping-run、底層 Unicode、缺字及應用程式
限制，統一列在 [`COMPETITOR-INCIDENTS.md`](COMPETITOR-INCIDENTS.md)。
