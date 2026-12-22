# ربط أداة Masked Files مع Muse from Meta (Custom Connector)

باش **Muse** يعيط للأداة ديال المونتاج مباشرة (بلا ما تدخل لـ Colab)، خاص السيرفر يكون مرفوع فـ الإنترنت برابط `HTTPS` (حيت Muse كيدعم **Custom Connectors** بنظام **MCP Streamable HTTP** ومفتاح `Bearer API Key`).

## الخطوة 1: ارفع الأداة لسيرفر سحابي (من التليفون)
عندك 3 خيارات:
- **Render.com** (أسهلهم: استعمل ملف `render.yaml` الموجود فالريبو، غير ربط GitHub واختار Create New Blueprint — كيجينيري `MASKED_FILES_API_KEY` أوتوماتيكياً).
- **Railway.app** (نفس الشي: اختار Repo ويدير Build لـ `Dockerfile` وزيد متغير البيئة `MASKED_FILES_API_KEY`).
- **أي VPS رخيص** (مثل Hetzner/DigitalOcean بـ ~4–5$ فالشهر، كيتفادى حدود الرام والـ sleep).

> 💡 *ملاحظة مهمة:* الخطط المجانية (free tier) غالباً فيها RAM قليل وكتطفى بعد مدة، والـ rendering ديال الفيديو + `Whisper` كيحتاج على الأقل **1GB–2GB RAM**. إلا بغيتي مجاني 100% استعمل **Google Colab** (`Masked_Files_Studio.ipynb`).

بعد ما يشتغل السيرفر، غادي يعطيك رابط بحال:
```
https://masked-files-editor.onrender.com
```
ومفتاح سري (`MASKED_FILES_API_KEY`).

---

## الخطوة 2: نسخ هاد الرسالة لـ Muse
فتح **Muse from Meta** وصيفط ليه هاد الرسالة (بدّل الرابط برابط سيرفرك):

```
Create a custom connector called Masked Files Editor.
- It is an MCP server at https://YOUR-SERVER-URL/mcp (streamable HTTP).
- It authenticates with the header Authorization: Bearer followed by my API key.
- Ask me for the API key in your secure credential prompt (do NOT ask me to paste it in chat).
- Save it so every chat can use it.
```

ملي تطلع ليك الخانة الآمنة ديال **Muse Secure Credentials Prompt**، حط فيها قيمة `MASKED_FILES_API_KEY` (ما تحطهاش فالشات!).

---

## الخطوة 3: كيفاش تخدم معاها يومياً؟
غير قول لـ **Muse**:
> "Prepare today's Masked Files episode about [القصة], upload the separate masked-host clips and real evidence photos to public links (or Drive), and call `Masked Files Editor` to render the 9:16 Reel with source labels. Poll until it finishes and give me the download link to review before posting to Black File / Masked Files."

الأدوات اللي غادي يلقاها **Muse** أوتوماتيكياً:
- `create_masked_files_episode` — كيبدا المونتاج وكيرجع `job_id`
- `get_render_status` — كيتابع الحالة وكيعطي رابط التحميل `download_url`
- `list_recent_episodes` — كيعرض آخر الحلقات المصاوبة
