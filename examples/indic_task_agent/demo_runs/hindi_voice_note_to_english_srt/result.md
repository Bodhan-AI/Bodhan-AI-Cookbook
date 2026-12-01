# Result: success

**Task:** Turn this Hindi voice note into English subtitles (SRT).

## Summary

Successfully transcribed the Hindi voice note, translated the transcript into English, and generated English SRT subtitles.

## Deliverables

- [`hindi_voice_note_en.en.srt`](artifacts/hindi_voice_note_en.en.srt): English subtitles in SRT format from the Hindi voice note. Language: English. Verification: **pass** (All 2 checks passed.).

## Assumptions

- The input audio is in Hindi and should be transcribed, translated to English, and formatted into SRT subtitles.

## Cost and runtime

| Model | Requests | Cache hits | Billed | Cost (₹) |
|---|---|---|---|---|
| indic-transcribe | 16 | 0 | 124.223 audio_seconds | 0.2070 |
| indic-translate | 16 | 0 | 357 output_tokens | 0.0071 |
| **Total** | | | | **0.2142** of 10.00 |

Tool calls: 5 of 30. LLM: 5 calls, 37435 tokens. Runtime: 29.9 s.

Speech recognition, translation, speech synthesis and OCR were done by Bodhan models through MCP tools. The LLM planned the work and wrote only English.
