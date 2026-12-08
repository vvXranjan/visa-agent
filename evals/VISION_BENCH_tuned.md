# Vision benchmark: reading passports from real-world photos

5 synthetic passport pages (fake people, marked SAMPLE), each in 6 conditions. A reading counts only if it passes all five check digits; the code refuses everything else and asks for a better photo.

**Correct readings** (out of 5). Wrong accepted readings are in brackets and must be 0.

| Reader | clean | blur | tilt | glare | low_light | phone | Total | Wrong | Seconds/page |
|---|---|---|---|---|---|---|---|---|---|
| model: gemma-3-4b tuned | 0 | 0 | 0 | 0 | 0 | 0 | 0/30 | 0 | 75.5 |

Conditions:

- **clean**: flat scan
- **blur**: out of focus
- **tilt**: page turned 3 to 7 degrees
- **glare**: lamp glare on the page
- **low_light**: dim room, grainy
- **phone**: phone photo: angle, blur, grain, WhatsApp-style JPEG

OCR engine: apple-ocr. Models: gemma-3-4b tuned at http://127.0.0.1:8090/v1.

Run it: `visa-agent vision-bench --models gemma3:4b` (see README, Vision).
