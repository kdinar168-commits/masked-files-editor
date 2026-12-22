# 🕵️ Masked Files — Auto Video Editor

أداة مونتاج أوتوماتيكية مصممة خصيصاً لـ **Masked Files** (كتخدم **100% من التليفون بلا PC**)، باش تكمل شغل **Muse from Meta**:

- **Muse** كيدير البحث، كيكتب السكريبت، كيجيب **صور الأدلة الحقيقية**، وكيولد **المقاطع المفرقة ديال المقدم المقنع**.
- **هاد الأداة** كتاخد كلشي وكتخرج **فيديو Reel (9:16 — 1080×1920)** واجد للنشر فـ Facebook / Instagram / TikTok / Shorts!

---

## شنو كدير الأداة أوتوماتيكياً؟
1. كتجمع **المقاطع المفرقة** (`01.mp4`, `02.mp4`, `03.mp4`...) بالترتيب وكتوحد الجودة والصوت ديالهم.
2. كتحيد السكات والفراغات (`--trim-silence`) باش الفيديو يجي مشدود وسريع.
3. كتزيد هوية **Masked Files** (أسود + أحمر متوهج + عداد **60 ثانية** + شريط تقدم).
4. كتحرك **صور الأدلة الحقيقية** بحركة زووم سينمائية (`Ken Burns`) مع بادج المصدر (مثلاً `FBI ARCHIVE` أو `NASA / JPL`) وإبقاء المقدم المقنع ظاهر في نافذة صغيرة (`PiP`).
5. كتكتب **السوبتايتلز بالإنجليزية كلمة بكلمة** (تلوين الكلمة اللي كاتقال بالأحمر المتوهج).
6. كتزيد **موسيقى غامضة بلا حقوق ملكية** ومؤثرات صوتية ملي كيبان دليل جديد مع خفض الموسيقى أوتوماتيكياً فاش كيهضر المقدم (`auto-ducking`).

---

## أسهل طريقة للاستعمال من التليفون (Google Colab)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/kdinar168-commits/masked-files-editor/blob/main/Masked_Files_Studio.ipynb)

1. كليكي على الزر لفوق (**Open in Colab**) من متصفح التليفون.
2. شغل الخلية **1️⃣ تثبيت الأدوات**.
3. شغل الخلية **2️⃣ رفع الملفات**: ختار المقاطع المفرقة + صور الأدلة الحقيقية + عمر عنوان القصة.
4. شغل الخلية **3️⃣ صاوب الفيديو** → وغادي يتيليشارجا **`masked_files_output.mp4`** لتليفونك!

---

## نصيحة ذكية لتسمية صور الأدلة
إلى سميتي الصورة بحال هاكا:
- `01_FBI_ARCHIVE__missing_car.jpg` → غادي يكتب فوقها أوتوماتيكياً **`SOURCE: FBI ARCHIVE`** وتحتها **`MISSING CAR`**.
- `02_NASA_JPL__signal_log.jpg` → غادي يكتب فوقها **`SOURCE: NASA JPL`** وتحتها **`SIGNAL LOG`**.

---

## تشغيل بالكود (CLI)
```bash
python3 render_masked_files.py \
  --clips-dir episode/clips \
  --evidence-dir episode/evidence \
  --episode episode/episode.json \
  --output masked_files_output.mp4 \
  --layout pip \
  --trim-silence
```

---

## ربطها مع Muse
1. خلي **Muse** يوجد ليك كل حلقة (السكريبت + المقاطع المفرقة + صور الأدلة).
2. ركب الفيديو بـ **Masked Files Studio** (كليك واحد فـ التليفون).
3. عطى الفيديو النهائي لـ **Muse** باش يكتب الكابشن/الهاشتاغات ويجدولو فصفحتك فـ Facebook / Instagram.
