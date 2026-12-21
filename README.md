# Galala University — Canvas + Outlook Smart Reminder

نظام ذكي يربط **Canvas LMS** مع **Outlook Calendar** ويبعتلك تنبيهات بصوت رنة عالية على الموبايل (عن طريق **ntfy** أو **Telegram**) لو عندك:
- **Quiz** قرب معاده
- **Assignment** فاضل عليه وقت قليل
- **Lecture** بدأت واتأخرت عليها

## التشغيل السريع على جهازك

```powershell
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

بعدين افتح المتصفح على: `http://127.0.0.1:8000`

## إزاي تربط Canvas من غير باسورد (أكثر أماناً)
1. افتح Canvas من بوابة جامعة الجلالة.
2. **الطريقة الأولى (الأفضل - API Token):**
   - ادخل على `Account` -> `Settings` -> `Approved Integrations` -> `+ New Access Token`.
   - انسخ الـ Token وحطه في Dashboard مع رابط Canvas.
3. **الطريقة الثانية (لو الجامعة قافلة الـ Token - Calendar Feed):**
   - ادخل على `Calendar` في Canvas -> اضغط `Calendar Feed` تحت على اليمين -> انسخ رابط الـ `.ics` وحطه في Dashboard.

## إزاي تخلي الموبايل يرن مجاناً (ntfy)
1. نزّل تطبيق **ntfy** على Android أو iOS (مجاني 100%).
2. اشترك في Topic باسم مميز ليك (مثلاً `gu-ahmed-reminder-2026`).
3. اكتب نفس اسم الـ Topic في الـ Dashboard واضغط **Test Ring**.
