# Evaluation results

Written by `python eval/run_eval.py` from what `main.py build` produced; no hand labels, no listening.

## Papers built (step 15)

| Paper | Read from | Questions (found / stated) | Marks (found / stated) | Marks missing | MCQs | VI alternatives | Audio files | Audio (min) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Science-SQP | text layer | 39 / 39 | 80 / 80 | none | 19 | 8 | 47 | 37.7 |
| Science-SQP_hi | indic-ocr | 39 / 39 | 63 / 80 | Q25, Q26, Q29, Q32, Q33, Q34, Q38 | 19 | 8 | 47 | 38.7 |
| SocialScience-SQP | text layer | 38 / 38 | 80 / 80 | none | 19 | 4 | 42 | 27.6 |
| SocialScience-SQP_hi | indic-ocr | 38 / 38 | 74 / 80 | Q18 | 20 | 4 | 42 | 29.3 |

## Self-consistency (step 16)

Each paper against its own General Instructions, its audio and its player. A check passes with 0 failures.

| Paper | structure (instructions) | MCQ options | VI alternatives | spoken text | audio files | player |
| --- | --- | --- | --- | --- | --- | --- |
| Science-SQP | pass | pass | pass | pass | pass | pass |
| Science-SQP_hi | **8 failed** | pass | pass | pass | pass | pass |
| SocialScience-SQP | pass | pass | pass | pass | pass | pass |
| SocialScience-SQP_hi | **3 failed** | **1 failed** | pass | pass | pass | pass |

### Science-SQP_hi

- structure (instructions): marks add up to 63, paper states 80
- structure (instructions): Q25: no marks found
- structure (instructions): Q26: no marks found
- structure (instructions): Q29: no marks found
- structure (instructions): Q32: no marks found
- structure (instructions): Q33: no marks found
- structure (instructions): Q34: no marks found
- structure (instructions): Q38: no marks found

### SocialScience-SQP_hi

- structure (instructions): marks add up to 74, paper states 80
- structure (instructions): section ब: marks add up to 14, instructions state 20
- structure (instructions): Q18: no marks found
- MCQ options: Q19: 1 options

### Hindi vs English

CBSE sets both editions from one paper, so every disagreement is an error in one of them (the check alone does not say which).

**Science-SQP**: 31/39 questions agree on marks, options and VI alternative.

- Q25: marks 2 (English) vs None (Hindi)
- Q26: marks 3 (English) vs None (Hindi)
- Q27: marks 3 (English) vs 5 (Hindi)
- Q29: marks 5 (English) vs None (Hindi)
- Q32: marks 1 (English) vs None (Hindi)
- Q33: marks 2 (English) vs None (Hindi)
- Q34: marks 2 (English) vs None (Hindi)
- Q38: marks 4 (English) vs None (Hindi)

**SocialScience-SQP**: 36/38 questions agree on marks, options and VI alternative.

- Q18: marks 4 (English) vs None (Hindi)
- Q19: marks 3 (English) vs 1 (Hindi)
- Q19: 0 options (English) vs 1 (Hindi)


## Marking-scheme cross-check (step 17)

Marks per question read from CBSE's own marking scheme for the same paper and language, compared with the parsed paper. Neither side is hand-labelled.

| Paper | Scheme rows read | Agree | Disagree | Missing in paper |
| --- | --- | --- | --- | --- |
| Science-SQP | 39/39 | 39 | 0 | 0 |
| Science-SQP_hi | 39/39 | 31 | 1 | 7 |
| SocialScience-SQP | 32/38 | 32 | 0 | 0 |
| SocialScience-SQP_hi | 35/38 | 32 | 2 | 1 |

### Science-SQP_hi

- Q27: paper 5, scheme 3
- Q25: no marks in paper; scheme 2
- Q26: no marks in paper; scheme 3
- Q29: no marks in paper; scheme 5
- Q32: no marks in paper; scheme 1
- Q33: no marks in paper; scheme 2
- Q34: no marks in paper; scheme 2
- Q38: no marks in paper; scheme 4

### SocialScience-SQP

- Q8: not read from the scheme
- Q9: not read from the scheme
- Q18: not read from the scheme
- Q19: not read from the scheme
- Q28: not read from the scheme
- Q35: not read from the scheme

### SocialScience-SQP_hi

- Q9: paper 2, scheme 1
- Q19: paper 1, scheme 3
- Q18: no marks in paper; scheme 4
- Q7: not read from the scheme
- Q27: not read from the scheme
- Q38: not read from the scheme

## OCR vs PDF text layer, English papers (step 18)

Each English paper parsed again from its cached indic-ocr output and compared with the parse of the clean text layer. CER = character edits / characters, on the spoken form of each question (after the verbaliser, so LaTeX vs Unicode and table pipes don't count), capped at 100% per question. It counts OCR misreadings and any parsing difference the OCR text causes, such as table cells read in another order.

| Paper | Questions found | Marks agree | Overall CER | Median CER | Questions with CER > 5% |
| --- | --- | --- | --- | --- | --- |
| Science-SQP | 37/39 | 29/39 | 23.4% | 0.3% | 10 |
| SocialScience-SQP | 38/38 | 37/38 | 3.7% | 0.1% | 5 |
- Science-SQP, parser notes on the OCR text: Q28–29: number not found; that text is part of Q27
- Science-SQP, marks that differ when parsed from OCR: Q15 (None), Q16 (None), Q17 (None), Q18 (None), Q27 (16), Q33 (None), Q34 (None), Q35 (None)

### Science-SQP: worst 5

- Q27: CER 100.0%; marks 16 from OCR, 3 from text layer
- Q28: CER 100.0% (not found in OCR)
- Q29: CER 100.0% (not found in OCR)
- Q36: CER 20.4%
- Q34: CER 19.8%; marks None from OCR, 2 from text layer
- SocialScience-SQP, marks that differ when parsed from OCR: Q21 (None)

### SocialScience-SQP: worst 5

- Q1: CER 32.8%
- Q34: CER 32.5%
- Q11: CER 28.2%
- Q9: CER 19.2%
- Q23: CER 5.1%

## Pronunciation round trip: indic-speak → indic-transcribe (step 19)

Every speech clip transcribed back and compared with the text sent to indic-speak. WER = word edits / words sent, after dropping punctuation and writing digits as words (ASR writes "20" for "twenty"). It flags clips the voice garbles, and also counts ASR's own errors, so it is an upper bound.

| Paper | Clips transcribed | ASR failed (excluded) | Audio sent (min) | Overall WER | Median WER | Questions with WER > 10% |
| --- | --- | --- | --- | --- | --- | --- |
| Science-SQP | 320/320 | 0 | 32.4 | 4.8% | 2.4% | 4 |
| Science-SQP_hi | 298/298 | 0 | 35.0 | 3.7% | 3.4% | 4 |
| SocialScience-SQP | 245/245 | 0 | 25.9 | 3.1% | 2.6% | 1 |
| SocialScience-SQP_hi | 242/242 | 0 | 27.7 | 4.3% | 3.6% | 4 |

### Science-SQP: worst 5

- Q28: WER 19.9%
  - sent: If Sara observed a change in colour of NaoH solution by using three millilitre of H two S O four, how many mL of N A O H did she add to the test tube initially?
  - heard: If Sarah observed a change in color of now H solution by using three milliliter of H2SO4 how many ME laths of NAOH did she add to the test tube initially
- Q21: WER 12.5%
  - sent: Option B: Acetic acid
  - heard: Option B Assetic Asset
- Q3: WER 11.4%
  - sent: Option C: Hunger: Pons in hindbrain
  - heard: Option C Hunger Pawns in Hinbren
- Q6: WER 11.2%
  - sent: one, Ozone layer helps in increasing the U V radiations reaching earth.
  - heard: One ozone layer helps in increasing the UV radiations reaching a
- Q23: WER 9.3%
  - sent: Option D: N A C L
  - heard: Option D NACL

### Science-SQP_hi: worst 5

- Q1: WER 18.9%
  - sent: विकल्प ख: कैक्टस, टिक्स, जूँ, जोंक और गाय
  - heard: विकल्प खा कैक्ट टेक्स जू जोंक और गाय
- Q23: WER 14.8%
  - sent: विकल्प ग: एन ए टू एस ओ फ़ोर
  - heard: विकल्प दिसो फोर
- Q7: WER 13.0%
  - sent: विकल्प क: जैविक खेती
  - heard: विकल्प का जैविक खेती
- Q3: WER 10.9%
  - sent: विकल्प ग: भूख: पञ्चमस्तिष्क में सेतु
  - heard: विकल्प भूख पंचमस्तिष्क में सेतु
- Q31: WER 9.2%
  - sent: विकल्प ग: आकाश का नीला रंग लाल और नारंगी जैसी लम्बी तरंगदैर्ध्य के कारण होता है, जो छोटी तरंगदैर्ध्य की तुलना में अधिक बिखरती हैं, जिससे नीला रंग अधिक स्पष्ट दिखाई देता है।
  - heard: विकल्प विकल्प आकाश का नीला रंग लाल और नारंगी जैसी लंबी तरंग दायर्ध्य के कारण होता है जो छोटी तरंग दायर्ध्य की तुलना में अधिक बिखरती हैं जिससे नीला रंग अधिक स्पष्ट दिखाई देता है

### SocialScience-SQP: worst 5

- Q37: WER 15.8%
  - sent: Highlight the significant three factors that have contr ibuted to the growth of globalisation.
  - heard: highlight the significant three factors that have contributed to the growth of globalization
- Q1: WER 8.8%
  - sent: A Frederic Sorrieu one Torch of enlightenments
  - heard: Frederick Soryu one torch of enlightenments
- Q19: WER 8.1%
  - sent: On the same outline map of India locate and label the following with suitable symbols: I. p, The dam in the Sutlej-Beas river basin, which is being used both for hydel power production and irrigation.
  - heard: On the same outline map of India locate and label the following with suitable symbols IP the dam in the Satluj BS river basin which is being used both for hydropower production and irrigation
- Q8: WER 6.7%
  - sent: Bombay Telegraph and Courier,
  - heard: Bombay Telegraf and CORIER
- Q19 (VI): WER 6.5%
  - sent: i Name the dam in the Mahanadi basin that i ntegrates conservation of water with flood control. small i small i Specify the name of a major sea port in West Bengal.
  - heard: I name the dam in the Mahanadi basin that I teach conservation of water with flood control Small I Small I Specify the name of a major seaport in West Bengal

### SocialScience-SQP_hi: worst 5

- Q1: WER 16.1%
  - sent: एक. क - चार, ख - एक, ग - दो, घ - तीन
  - heard: एक का चार खा एक गा दो घा तीन
- Q14: WER 15.2%
  - sent: विकल्प क: हरियाणा
  - heard: विकल्प हरियाणा
- Q32: WER 15.2%
  - sent: विकल्प घ: सेंट्रल बैंक आफ इंडिया
  - heard: विकल्प बिकल्प सेंट्रल बैंक ऑफ इंडिया
- Q3: WER 10.3%
  - sent: उन्नीस वीं सदी में यूरोप के हजारों लोग निम्नलिखित मे से किस एक कारण से भागकर अमरीका चले गए थे?
  - heard: उन्नीसवीं सदी में यूरोप के हज़ारों लोग निम्नलिखित में से किस एक कारण से भागकर अमरीका चले गए थे
- Q11: WER 9.9%
  - sent: प्रश्न ग्यारह। एक अंक।
  - heard: प्रश्न ग्यारह एक अंग

## Voice commands (offline recogniser)

Each command phrase is voiced by indic-speak (voice Kavya) and recognised by the Vosk model the player loads, limited to the command list, then matched with `voice.match` (the player's rule). Noisy: the same clip with white noise at 10 dB SNR. “Question N” goes up to the paper's last question, as in the player. False triggers: question sentences from the built papers (already voiced, so free) read into the same recogniser while C is held; a match presses a key. An option line that starts with its own command (“Option A: …” heard as “option a”) is not counted: that key is the right one.

| Language | Model | Commands | Right (clean) | Right (noisy) | False triggers |
| --- | --- | --- | --- | --- | --- |
| hi | vosk-model-small-hi-0.22 | 64 of 64 voiced | 63/64 (98%) | 58/64 (91%) | 6/490 |
| en | vosk-model-small-en-in-0.4 | 66 of 66 voiced | 64/66 (97%) | 58/66 (88%) | 1/527 |

Misses:
- hi, clean: said “विकल्प क”, heard “विकल्प”
- en, clean: said “help”, heard “”
- en, clean: said “option a”, heard “option d”
- hi, noisy: said “रुको”, heard “”
- hi, noisy: said “तेज”, heard “से”
- hi, noisy: said “विकल्प क”, heard “विकल्प”
- hi, noisy: said “विकल्प ग”, heard “विकल्प”
- hi, noisy: said “विकल्प घ”, heard “विकल्प ख”
- hi, noisy: said “प्रश्न तीन”, heard “प्रश्न तीस”
- en, noisy: said “pause”, heard “five”
- en, noisy: said “normal speed”, heard “normal c”
- en, noisy: said “help”, heard “”
- en, noisy: said “done”, heard “”
- en, noisy: said “option a”, heard “option c”
- en, noisy: said “option b”, heard “option d”
- en, noisy: said “question three”, heard “question c”
- en, noisy: said “question thirty eight”, heard “question thirteen”
- hi, false trigger: “विकल्प क: जैविक खेती” heard as “विकल्प ख”
- hi, false trigger: “विकल्प ख: बाल गंगाधर तिलक” heard as “विकल्प ग”
- hi, false trigger: “भाग क: भारतीयों के लिए पूर्ण स्वराज की मांग के लिए” heard as “अंक”
- hi, false trigger: “विकल्प ग: लगातार युद्धों और राजनीतिक अस्थिरता के कारण” heard as “विकल्प विकल्प क”
- hi, false trigger: “विकल्प ख: संरक्षित क्षेत्रों में मनुष्यों एवं वन्य जीवों में” heard as “विकल्प घ”
- hi, false trigger: “विकल्प क: हरियाणा” heard as “विकल्प ख”
- en, false trigger: “Justify your answer.” heard as “question five”

Limits: one synthetic voice, not students' voices; white noise, not a classroom. A test with students is the step this cannot replace.

## Player in a headless browser (step 20)

`tests/test_player_browser.py` drives `player.html` in headless Chrome: every key on a small paper (checking the live-region announcement and which audio file plays), then N through every question of each built paper, in VI mode and out of it, checking that its number is announced and its audio plays. It also checks captions, repeat sentence, one option again, flags, done/left, text size and contrast, voice commands through the test hook, the offline exam bundle, and two spoken commands end to end (a Bodhan-voiced clip in a fake microphone, Vosk in the page).

Result: **10 passed in 57.31s**

## Cost and time per paper (step 21)

Billed units of one build from scratch, at Bodhan list prices (Dec 3 2026): indic-ocr ₹0.20 per page, indic-speak ₹6 per 10,000 characters, indic-transcribe ₹0.10 per audio minute. English papers use the PDF text layer, so they need no OCR. indic-transliterate (a dozen short phrases in all, ₹0.20 per 10,000 tokens) rounds to ₹0.00. Re-running a built paper costs nothing: every page, clip and transcript is cached.

Time is estimated from the throughput seen today: 8.8 s per OCR page (55 pages), 7.9 s per speech clip with 2 workers (2041 clips, rate-limit waits included), 4.3 s per transcribed clip (1770 clips).

| Paper | OCR pages | Speech clips | Speech characters | Audio (min) | Build cost | Build time | Round-trip eval cost | Eval time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Science-SQP | 0 | 320 | 24,014 | 37.7 | ₹14.41 | 42 min | ₹3.77 | 23 min |
| Science-SQP_hi | 17 | 298 | 23,428 | 38.7 | ₹17.46 | 42 min | ₹3.87 | 21 min |
| SocialScience-SQP | 0 | 245 | 20,551 | 27.6 | ₹12.33 | 32 min | ₹2.76 | 18 min |
| SocialScience-SQP_hi | 11 | 242 | 19,073 | 29.3 | ₹13.64 | 33 min | ₹2.93 | 17 min |
| **All 4** | 28 | 1105 | 87,066 | 133.4 | **₹57.84** | 150 min | ₹13.34 | 80 min |
