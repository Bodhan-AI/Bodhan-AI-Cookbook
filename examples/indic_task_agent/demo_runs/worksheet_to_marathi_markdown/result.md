# Result: success

**Task:** Convert this worksheet photo into Marathi Markdown. Keep the table intact.

## Summary

Converted the worksheet photo into Marathi Markdown with the table intact using Indic-OCR and Indic-Translate.

## Deliverables

- [`worksheet_marathi.mr-2.md`](artifacts/worksheet_marathi.mr-2.md): Marathi Markdown version of the worksheet with table intact. Language: Marathi. Verification: **pass** (All 7 checks passed.).

### worksheet_marathi.mr-2.md

साप्ताहिक पर्जन्यपत्रक

तक्ता भरा. मग खालील प्रश्नांची उत्तरे द्या.

| दिवस | पाऊस (मिमी) | टीप |
| :--- | :--- | :--- |
| सोमवार | 12 | हलका पाऊस |
| मंगळवार | 0 | सनी |
| बुधवार | 35 | रात्रीचे वादळ |
| गुरुवार | 8 | हलका पाऊस |
| शुक्रवार | 20 | टँक अर्धी भरलेली आहे. |

1. सर्वाधिक पाऊस कोणत्या दिवशी पडला?
2. आठवड्यातील एकूण पाऊस किती आहे?

## Assumptions

- The input worksheet is in English or another Indian script and needs to be OCR'd and then translated into Marathi Markdown with tables intact.

## Cost and runtime

| Model | Requests | Cache hits | Billed | Cost (₹) |
|---|---|---|---|---|
| indic-ocr | 1 | 0 | 1 images | 0.2000 |
| indic-translate | 17 | 16 | 105 output_tokens | 0.0021 |
| **Total** | | | | **0.2021** of 4.00 |

Tool calls: 5 of 30. LLM: 5 calls, 36460 tokens. Runtime: 117.2 s.

Speech recognition, translation, speech synthesis and OCR were done by Bodhan models through MCP tools. The LLM planned the work and wrote only English.
