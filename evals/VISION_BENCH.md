# Vision benchmark: reading passports from real-world photos

20 synthetic passport pages (fake people, marked SAMPLE), each in 6 conditions. A reading counts only if it passes all five check digits; the code refuses everything else and asks for a better photo.

**Correct readings** (out of 20). Wrong accepted readings are in brackets and must be 0.

| Reader | clean | blur | tilt | glare | low_light | phone | Total | Wrong | Seconds/page |
|---|---|---|---|---|---|---|---|---|---|
| tesseract (page) | 17 | 9 | 18 | 13 | 0 | 11 | 68/120 | 0 | 1.2 |
| product, OCR only | 18 | 13 | 19 | 14 | 10 | 14 | 88/120 | 0 | 1.4 |

Conditions:

- **clean**: flat scan
- **blur**: out of focus
- **tilt**: page turned 3 to 7 degrees
- **glare**: lamp glare on the page
- **low_light**: dim room, grainy
- **phone**: phone photo: angle, blur, grain, WhatsApp-style JPEG

OCR engine: tesseract. Models: none.

Run it: `visa-agent vision-bench --models gemma3:4b` (see README, Vision).
