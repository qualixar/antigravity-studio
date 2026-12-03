# Antigravity Studio: हिंदी में जल्दी शुरुआत

Antigravity Studio आपके कंप्यूटर पर चलने वाला एक फ़िल्म स्टूडियो है। आप कहानी देते हैं, और यह हर शॉट में वही चेहरे, वही कपड़े और वही जगह बनाए रखने में मदद करता है। हर शॉट की जाँच होती है और हर फ़ाइल की रसीद (SHA-256) बनती है।

अंग्रेज़ी में पूरी गाइड: [getting-started.md](getting-started.md)

## 1. इंस्टॉल करें (एक लाइन)

सबसे आसान तरीका: अपने AI एजेंट (Claude Code या Google Antigravity) में यह लाइन चिपकाएँ:

```text
Install Antigravity Studio for me: follow https://github.com/qualixar/antigravity-studio/blob/main/SETUP.md exactly, then run agstudio setup and walk me through it.
```

एजेंट हर कदम सरल भाषा में समझाएगा और कोई भी चीज़ इंस्टॉल करने से पहले आपसे पूछेगा।

सीधे इंस्टॉल करना चाहें तो:

- macOS या Linux, टर्मिनल में:

  ```bash
  curl -LsSf https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.sh | sh
  ```

- Windows, PowerShell में:

  ```powershell
  irm https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.ps1 | iex
  ```

पहले से Python या FFmpeg इंस्टॉल करने की ज़रूरत नहीं है। यह सब आपके अपने यूज़र फ़ोल्डर में होता है, एडमिन पासवर्ड नहीं माँगा जाता।

## 2. पहली बार सेटअप

```bash
agstudio setup
```

यह आपसे कुछ सरल सवाल पूछेगा: आप कौन-सा ऐप इस्तेमाल करते हैं, क्या आपके पास Google Flow की सदस्यता है, और क्या आप Google AI Studio की API key जोड़ना चाहते हैं। हर सवाल का जवाब "हाँ" या "नहीं" में दे सकते हैं। सब कुछ अपने-आप ठीक करवाना हो तो `agstudio setup --yes` चलाएँ।

## 3. Google से कैसे जुड़ें (दो रास्ते)

**रास्ता क: Google AI Studio की API key।** [aistudio.google.com](https://aistudio.google.com) से मुफ़्त key बनाएँ और चलाएँ:

```bash
agstudio connect google
```

key आपके कंप्यूटर के keychain में रखी जाती है, किसी फ़ाइल या वेब पते में नहीं। मुफ़्त key से टेक्स्ट, जाँच (judge) और आवाज़ (TTS) चलते हैं। **फ़ोटो और वीडियो बनाने के लिए बिलिंग चाहिए**, क्योंकि Google के फ़ोटो और Omni वीडियो मॉडल मुफ़्त नहीं हैं (Google का मूल्य-पृष्ठ, 3 दिसंबर 2026)।

मुफ़्त स्तर पर Google आपके भेजे टेक्स्ट को अपने उत्पाद बेहतर करने में इस्तेमाल कर सकता है। निजी स्क्रिप्ट के लिए बिलिंग वाली key इस्तेमाल करें।

**रास्ता ख: Google Flow, अपने Chrome में।** अगर आपके पास Flow की सदस्यता है, तो स्टूडियो एक अलग Chrome विंडो खोलता है। उसमें Google में एक बार आप खुद साइन इन करते हैं। स्टूडियो आपका पासवर्ड कभी नहीं देखता। शुरू में "Generate" बटन आप खुद दबाते हैं। पूरी जानकारी: [browser.md](browser.md)।

Google AI Pro या Ultra प्लान से API key का कोटा नहीं मिलता। वे सिर्फ़ Google के अपने ऐप्स में चलते हैं।

## 4. पहला प्रोजेक्ट

सबसे पहले प्रोजेक्ट फ़ोल्डर बनाएँ। यह कमांड फ़ोल्डर के साथ `movie.manifest.json` भी लिखती है, जिसके बिना आगे की कमांड (`template apply`, `review-page`, `package youtube`) नहीं चलतीं:

```bash
agstudio movie init ~/Movies/meri-film --template blank
```

अगर आपकी फ़िल्म में चेहरे नहीं हैं (सिर्फ़ तस्वीरें, गति और आवाज़), तो इसकी जगह यह चलाएँ:

```bash
agstudio faceless init --project-dir ~/Movies/meri-film --title "मेरी पहली फ़िल्म" --n-beats 6
```

फिर टेम्पलेट लगाएँ:

```bash
agstudio templates list
agstudio template apply --project-dir ~/Movies/meri-film --name short_film
```

टेम्पलेट: `short_film` (150 सेकंड), `youtube_short` (45 सेकंड, खड़ा), `ad` (30 सेकंड), `explainer` (120 सेकंड), `music_video` (120 सेकंड)। अपनी लिखी स्क्रिप्ट से शुरू करना हो तो:

```bash
agstudio script import --project-dir ~/Movies/meri-film --path ~/Documents/script.docx
```

(`.txt`, `.md`, `.fdx` और `.docx` चलते हैं।)

## 5. आवाज़

```bash
agstudio voice map --project-dir ~/Movies/meri-film --character rudra --voice-name Kore
agstudio voice line --project-dir ~/Movies/meri-film --character rudra --lang hi --text "नमस्ते, मैं रुद्र हूँ।"
```

हर किरदार की अपनी आवाज़ तय होती है। आवाज़ की फ़ाइल कभी खींची-तानी (time-stretch) नहीं जाती।

## 6. जाँचें और मंज़ूरी दें

```bash
agstudio review-page --project-dir ~/Movies/meri-film
```

यह कमांड तभी चलती है जब प्रोजेक्ट फ़ोल्डर में कदम 4 वाली manifest फ़ाइल हो। यह `review/index.html` बनाती है। उसे ब्राउज़र में खोलें: स्टोरीबोर्ड, हर टेक के स्कोर, अब तक का खर्च, और हर चीज़ के लिए मंज़ूर करने या दोबारा शूट करने की कमांड दिखती है। कमांड कॉपी करके चलाएँ। कोई सर्वर नहीं चलता।

## 7. YouTube के लिए तैयार करें

थंबनेल के लिए कम से कम एक स्टोरीबोर्ड फ़्रेम मंज़ूर होना चाहिए। उसके लिए `movie.manifest.json` में हर शॉट का असली प्रॉम्प्ट लिखें (खाली जगह वाला प्रॉम्प्ट कभी जनरेट नहीं होता; `agstudio lint --project-dir ~/Movies/meri-film` जाँच लेता है), फिर क्रम से `agstudio storyboard generate --project-dir ~/Movies/meri-film`, `agstudio keyframes --project-dir ~/Movies/meri-film` (जाँच) और `agstudio storyboard approve --project-dir ~/Movies/meri-film --shot-ids shot_01` चलाएँ (पूरा क्रम: [cast-lock.md](cast-lock.md))।

```bash
agstudio package youtube --project-dir ~/Movies/meri-film --title "मेरी पहली फ़िल्म" --description-lang hi
agstudio export preset --project-dir ~/Movies/meri-film --input exports/movie_master.mp4 --preset shorts_9x16
```

पहली कमांड थंबनेल (1280x720) और चैप्टर बनाती है। दूसरी वीडियो को YouTube (16:9), Shorts (9:16) या Instagram (4:5) के नाप में ढालती है। आवाज़ की ऊँचाई (loudness) दोबारा नहीं बदली जाती।

## खर्च पर नियंत्रण

हर प्रोजेक्ट की डिफ़ॉल्ट खर्च-सीमा **25 डॉलर** है। इससे ज़्यादा खर्च वाला कदम चलने से पहले ही रोक दिया जाता है।

```bash
agstudio budget status --project-dir ~/Movies/meri-film
agstudio budget set-cap --project-dir ~/Movies/meri-film --usd 10
```

## गोपनीयता

कोई टेलीमेट्री नहीं है। आपकी API key आपके कंप्यूटर के keychain में रहती है। Google का लॉगिन आपके अपने ब्राउज़र में रहता है।

Flow में बनी फ़ाइलें लगभग 18 महीने बाद हट सकती हैं, इसलिए अपनी फ़ाइलों की कॉपी अपने प्रोजेक्ट फ़ोल्डर में रखें।

अटक जाएँ तो: [troubleshooting.md](troubleshooting.md)
