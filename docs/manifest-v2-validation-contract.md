# Manifest v2 و Python Runtime Inventory v1 — قرارداد اعتبارسنجی

**وضعیت:** قرارداد طراحی مصوب؛ مستقل از Manifest v1.  
**دامنه:** Schema، قواعد معنایی، کاتالوگ خطا و ماتریس آزمون. این سند به‌تنهایی پیاده‌سازی Validator/Builder/Runtime محسوب نمی‌شود.

## 1. تصمیم Wheel Artifact

هر عضو `python_runtime.external_dependencies` باید `wheel_artifact_id` داشته باشد. این شناسه به Artifact واقعی Wheel در Release اشاره می‌کند و `wheel_sha256` باید دقیقاً با SHA-256 محتوای همان Artifact برابر باشد. Wheel Artifact و Inventory Artifact دو نقش متفاوت دارند:

- Wheel: منشأ و هویت بستهٔ ورودی Build.
- Inventory: وضعیت دقیق فایل‌های نصب‌شده در Environment.

هر دو باید Artifactهای Release باشند و Hash آن‌ها زیر پوشش امضای Manifest قرار گیرد.

## 2. قواعد معنایی

Schema ساختار و نوع داده را کنترل می‌کند؛ قواعد زیر پس از Schema و پیش از پذیرش Manifest/Runtime اجرا می‌شوند.

| کد | قاعده |
|---|---|
| SEM-001 | شناسه‌ها در هر فضای نام مربوط یکتا هستند؛ Artifact pathها نیز یکتا هستند. |
| SEM-002 | `python_runtime.environment_id` باید به Environment با `kind=python` ارجاع دهد. |
| SEM-003 | هر Manifest v2 دقیقاً یک Python Runtime دارد. |
| SEM-004 | نام Module/Package تکراری یا دارای تعارض سلسله‌مراتبی ممنوع است. |
| SEM-005 | مسیر Artifact مربوط به Module باید با نام منطقی Module و پسوند `.py` منطبق باشد. |
| SEM-006 | مسیر Artifact مربوط به Package باید با مسیر Package و `__init__.py` منطبق باشد. |
| SEM-007 | Namespace Package، فایل `.pyc` و Native Extension در این نسخه ممنوع‌اند. |
| SEM-008 | هر Resource باید به Package تعریف‌شده و Artifact موجود ارجاع دهد؛ مسیر باید Canonical و داخل محدودهٔ Package باشد. |
| SEM-009 | نام Distribution پس از PEP 503 normalization یکتا است. |
| SEM-010 | هر `external_dependency_id` در Dependency Node باید به Dependency تعریف‌شده اشاره کند. |
| SEM-011 | External Dependencyهای لازم Runtime باید در Inventory متناظر پوشش داده شوند. |
| SEM-012 | هر فایل Inventory باید در دقیقاً یک `scan_root` قرار گیرد. |
| SEM-013 | `scan_roots` نباید هم‌پوشانی یا رابطهٔ والد/فرزند داشته باشند. |
| SEM-014 | هر فایل فقط یک مالک Distribution دارد؛ مالکیت تکراری یا مبهم رد می‌شود. |
| SEM-015 | هیچ فایل اضافه و بدون مالک در محدودهٔ Scan باقی نمی‌ماند. |
| SEM-016 | Inventory Artifact باید موجود باشد و Hash آن با محتوای واقعی Artifact برابر باشد. |
| SEM-017 | `environment_id` داخل Inventory باید با Python Runtime برابر باشد. |
| SEM-018 | Wheel Artifact باید موجود باشد و Hash آن با `wheel_sha256` برابر باشد. |
| SEM-019 | هر Dependency باید دقیقاً به Wheel Artifact و Inventory Artifact مورد انتظار همان Release متصل باشد. |
| SEM-020 | مسیرها باید POSIX و Canonical باشند؛ مسیر مطلق، traversal، separator نامعتبر، symlink و فایل غیر-Regular رد می‌شوند. |
| SEM-021 | هیچ Artifact path با فایل‌های کنترلی Release مانند `manifest.json` یا `manifest.sig` تعارض ندارد. |
| SEM-022 | نام Importها بین Ilan، Standard Library و External Distributionها نباید مالکیت مبهم یا متداخل داشته باشد. |
| SEM-023 | هر Tool فقط به External Dependencyهایی دسترسی دارد که در Dependency Node خودش صریحاً ثبت شده‌اند. |
| SEM-024 | Inventory باید تمام فایل‌های نصب‌شدهٔ متعلق به Distribution را پوشش دهد، شامل داده، باینری و Metadata. |

## 3. کاتالوگ خطاهای Validator

| کد | سطح | معنی / اقدام |
|---|---|---|
| SCH-001 | reject | ساختار Manifest با JSON Schema v2 سازگار نیست. |
| SCH-002 | reject | ساختار Inventory با JSON Schema v1 سازگار نیست. |
| REF-001 | reject | شناسهٔ Artifact/Environment/Dependency ارجاع‌شده وجود ندارد. |
| DUP-001 | reject | شناسه، نام منطقی، مسیر یا مالکیت تکراری است. |
| PYR-001 | reject | Environment یا هویت Python با Runtime تعریف‌شده تطبیق ندارد. |
| PYR-002 | reject | بیش از یک Python Runtime یا Runtime ناقص تعریف شده است. |
| MOD-001 | reject | نگاشت Module/Package ناسازگار، مبهم یا خارج از Artifactهای مجاز است. |
| MOD-002 | reject | Package فاقد `__init__.py` است یا نوع فایل پشتیبانی نمی‌شود. |
| RES-001 | reject | Resource به Package/Artifact معتبر ارجاع نمی‌دهد یا مسیر آن ناامن است. |
| DEP-001 | reject | Distribution تکراری یا نام/نسخهٔ نامعتبر است. |
| DEP-002 | reject | Wheel Artifact وجود ندارد یا Hash آن با `wheel_sha256` برابر نیست. |
| DEP-003 | reject | Tool به Dependency اعلام‌نشده دسترسی دارد یا ارجاع Dependency نامعتبر است. |
| INV-001 | reject | Inventory Artifact مفقود، نامعتبر یا دارای Hash نادرست است. |
| INV-002 | reject | فایل نصب‌شده مفقود، تغییرکرده یا اضافه است. |
| INV-003 | reject | فایل/مسیر symlink، غیر-Regular، خارج از Scan Root یا غیر Canonical است. |
| INV-004 | reject | Scan Rootها هم‌پوشان‌اند یا مالکیت فایل مبهم است. |
| IMP-001 | reject | Import name بین منابع مختلف مالکیت متداخل دارد. |
| REL-001 | reject | مجموعهٔ فایل‌های Release با Artifactهای Manifest تطبیق ندارد. |

**قاعدهٔ عمومی:** تمام خطاهای بالا در اعتبارسنجی Release/Runtime حالت Fail Closed دارند. پیام خطا باید کد، شناسهٔ مرتبط و مسیر منطقی را ثبت کند؛ از افشای Secret یا محتوای حساس جلوگیری شود.

## 4. ماتریس آزمون

| شناسه | نوع | ورودی/دستکاری | نتیجهٔ مورد انتظار |
|---|---|---|---|
| T-SCH-01 | مثبت | Manifest v2 کامل با یک Runtime | پذیرش Schema |
| T-SCH-02 | منفی | حذف `wheel_artifact_id` | SCH-001 |
| T-SCH-03 | منفی | فیلد ناشناخته در شیء Strict | SCH-001 |
| T-REF-01 | منفی | Artifact ID ناشناخته | REF-001 |
| T-PYR-01 | مثبت | Environment از نوع Python و هویت منطبق | پذیرش |
| T-PYR-02 | منفی | Environment از نوع Docker برای Runtime | PYR-001 |
| T-MOD-01 | مثبت | Module و Package صریح با Artifactهای متناظر | پذیرش |
| T-MOD-02 | منفی | Package بدون `__init__.py` | MOD-002 |
| T-MOD-03 | منفی | Namespace Package یا Native Extension | MOD-002 |
| T-RES-01 | منفی | Resource با traversal یا Package ناشناخته | RES-001 |
| T-DEP-01 | مثبت | Wheel Artifact با Hash دقیق | پذیرش |
| T-DEP-02 | منفی | Wheel Artifact با Hash متفاوت | DEP-002 |
| T-DEP-03 | منفی | Distribution تکراری پس از PEP 503 | DEP-001 |
| T-INV-01 | مثبت | Inventory کامل و بدون هم‌پوشانی | پذیرش |
| T-INV-02 | منفی | فایل نصب‌شدهٔ مفقود یا تغییرکرده | INV-002 |
| T-INV-03 | منفی | فایل اضافه داخل Scan Root | INV-002 |
| T-INV-04 | منفی | Symlink یا فایل غیر-Regular | INV-003 |
| T-INV-05 | منفی | Scan Root والد/فرزند | INV-004 |
| T-INV-06 | منفی | فایل با دو مالک Distribution | INV-004 |
| T-IMP-01 | منفی | Import name متداخل بین دو Distribution | IMP-001 |
| T-REL-01 | منفی | Artifact اضافه/مفقود در Release | REL-001 |
| T-RT-01 | منفی | Python version/cache_tag/soabi متفاوت | PYR-001 |
| T-RT-02 | منفی | Runtime قبل از Inventory verification فعال شود | راه‌اندازی باید متوقف شود |

## 5. ترتیب اجرای اعتبارسنجی

1. تشخیص نسخه و انتخاب Validator مستقل؛ v1 فقط با Validator v1 و v2 فقط با Validator v2.
2. اعتبارسنجی Schema و ساختار Canonical Manifest.
3. بررسی امضا، Trust و تمامیت مجموعهٔ فایل‌های Release.
4. بررسی ارجاعات، یکتایی‌ها، Environment و قواعد Module/Package/Resource.
5. بررسی Wheel Artifactها و تطبیق Hashها.
6. خواندن Inventory فقط از VerifiedRelease و اعتبارسنجی ساختاری/معنایی آن.
7. پیش از فعال‌سازی Finder/Loader، تطبیق Python identity و اسکن کامل Environment.
8. فعال‌سازی Loader فقط پس از موفقیت همهٔ مراحل.

## 6. مرز اجرا

این قرارداد در شاخهٔ مستقل طراحی نگهداری می‌شود. هیچ تغییر Manifest v1، Runtime، Finder/Loader، Builder اجرایی، Inventory Generator اجرایی، کلید، محیط مجازی یا `main.py` در این مرحله مجاز/مفروض نیست. پیاده‌سازی کد در مرحله‌ای جداگانه و پس از بازبینی قرارداد انجام می‌شود.

## 7. وضعیت پیاده‌سازی Validator مستقل v2

در شاخهٔ `feature/manifest-v2-contract` کد مستقل زیر اضافه شده است:

- `ilan-bootstrap/manifest_core/validation_v2.py`: بارگذاری و بررسی Schemaهای v2/Inventory، رد JSON دارای کلید تکراری یا مقدار عددی غیرمجاز، اعتبارسنجی ارجاعات، یکتایی‌ها، نگاشت Module/Package/Resource، تعارض سلسله‌مراتبی Import، PEP 503، Wheel Artifact و قواعد ساختاری Inventory.
- `ilan-bootstrap/manifest_core/manifest_dispatch.py`: انتخاب صریح Validator بر اساس `manifest_version`؛ نسخه‌های ناشناخته رد می‌شوند و هیچ Upgrade ضمنی انجام نمی‌شود.
- `ilan-bootstrap/tests/test_manifest_v2_validation.py`: آزمون‌های مثبت و منفی برای Schema، Wheel hash، Environment، Dependency graph، PEP 503، Module/Resource، Scan Root و Inventory ownership.
- `manifest_core/__init__.py`: APIهای جدید v2 را Export می‌کند؛ پیاده‌سازی v1 در `validation.py` تغییر نکرده است.

APIهای اصلی:
- `validate_manifest_v2(manifest)`
- `parse_manifest_v2_json(raw)`
- `validate_python_runtime_inventory_v1(inventory, manifest=None)`
- `parse_python_runtime_inventory_v1_json(raw)`
- `validate_manifest_and_inventory_v2(manifest, inventory)`
- `validate_manifest_by_version(manifest)`

### پوشش فعلی و محدودیت‌ها

Validator فعلی داده‌های Manifest و Inventory را بررسی می‌کند؛ اما اسکن واقعی فایل‌سیستم یا اعتبارسنجی Release v2 را انجام نمی‌دهد. موارد زیر عمداً به مرحلهٔ Release Verifier v2 / Inventory Scanner / Runtime موکول‌اند:

- مقایسهٔ بایت‌های واقعی Wheel و Inventory Artifact با Hashهای Manifest؛ در این مرحله فقط تطابق Hash اعلام‌شدهٔ Wheel با Hash Artifact record بررسی می‌شود.
- کشف فایل اضافه، مفقود، تغییرکرده، symlink یا فایل غیر-Regular در Environment واقعی.
- اثبات اینکه هر فایل نصب‌شدهٔ واقعی در Scan Root مالک معتبر دارد.
- تطبیق Python implementation/version/cache_tag/platform/SOABI با Interpreter در حال اجرا.
- بررسی امضا، Trust و مجموعهٔ کامل فایل‌های Release برای Manifest v2؛ ReleaseVerifier فعلی فقط مسیر v1 را می‌پذیرد.
- فعال‌سازی یا جلوگیری اجرایی از فعال‌سازی Finder/Loader.

بنابراین قبولی این Validator به‌تنهایی مجوز اجرای Python Runtime یا اثبات تمامیت Release نیست. تا زمان تکمیل Release Verifier v2 و Inventory Scanner، مصرف Manifest v2 در مسیر Runtime ممنوع باقی می‌ماند.

## 8. پیاده‌سازی مستقل Release Verifier v2

در شاخهٔ `feature/manifest-v2-contract` این اجزا اضافه شده‌اند:

- `ilan-bootstrap/manifest_core/release_verifier_v2.py`: کلاس‌های `ReleaseVerifierV2`، `VerifiedReleaseV2` و `ReleaseV2VerificationError`.
- `ilan-bootstrap/tests/test_manifest_release_verifier_v2.py`: آزمون‌های مثبت و منفی Release v2.
- `manifest_core/__init__.py`: Export API جدید، بدون تغییر ReleaseVerifier v1.

### ترتیب بررسی در ReleaseVerifierV2

1. Parse و اعتبارسنجی Trust Configuration؛ رد کلید تکراری، کلید نامعتبر و زمان نامعتبر.
2. بازکردن Release Root با `ArtifactReader` و فهرست‌برداری امن؛ رد Symlink و ورودی غیر-Regular.
3. خواندن Manifest و رد نسخه‌ای غیر از v2، JSON نامعتبر/دارای کلید تکراری و بایت‌های غیرCanonical.
4. بررسی امضای Detached Ed25519 با کلید فعال مورداعتماد، با رعایت وضعیت Revoked و بازهٔ اعتبار کلید.
5. مقایسهٔ دقیق مجموعهٔ فایل‌های واقعی با دو فایل کنترلی و تمام Artifactهای اعلام‌شده؛ رد فایل اضافه یا مفقود.
6. خواندن هر Artifact با مسیر امن و مقایسهٔ SHA-256 بایت واقعی با Manifest.
7. کنترل اینکه هر Wheel Artifact واقعاً با پسوند `.whl` ارجاع شده و Hash بایت واقعی آن با `wheel_sha256` برابر است.
8. خواندن Inventory فقط از بایت‌های Verified Artifact، Parse امن آن و اجرای کنترل‌های ساختاری و معنایی Inventory در برابر Manifest.
9. بازگرداندن `VerifiedReleaseV2` که بایت دقیق Manifest، Signature، Artifactها و دادهٔ Inventory تأییدشده را نگه می‌دارد.

Verifier از Signature helper نسخهٔ v1 استفاده نمی‌کند؛ چون آن helper Manifest v1 را اعتبارسنجی می‌کند. مسیر Ed25519 v2 مستقل است و از Canonical JCS و Trust primitives مشترک استفاده می‌کند.

### آزمون‌ها و نتیجه

آزمون‌ها موارد زیر را پوشش می‌دهند:
- Release v2 معتبر و بازگشت بایت‌های تأییدشده.
- رد Manifest v1 در Verifier v2.
- امضای جعلی و کلید Revoked.
- تغییر Wheel یا Inventory Artifact.
- عدم تطابق معنایی Environment در Inventory.
- فایل اضافه و Symlink.
- Manifest غیرCanonical و Trust JSON دارای کلید تکراری.

GitHub Actions با Python 3.10 روی Commit زیر موفق شد:

`24a514415c077219c6c0bb5aede433d6788ce3fe`

- Workflow run: `49787287852`
- نتیجه: **275 passed in 1.64s**

گزارش CI: https://github.com/retashop2020-boop/program/actions/runs/49787287852

### محدودیت امنیتی باقی‌مانده

این Verifier، فایل Inventory را از Release تأیید می‌کند؛ اما هنوز Python Environment زنده را اسکن و با Inventory مقایسه نمی‌کند. همچنین هویت Interpreter در حال اجرا را کنترل نمی‌کند و Runtime/Finder/Loader را فعال نمی‌کند.

خروجی `VerifiedReleaseV2` یک Snapshot از بایت‌های تأییدشده است. مصرف‌کنندهٔ آینده باید فقط از همین بایت‌ها استفاده کند و نباید Artifact را دوباره از مسیر Release باز کند. همان محدودیت TOCTOU قبلی پابرجاست: Release Root باید در زمان Verify و مصرف غیرقابل‌تغییر و خارج از دسترس نوشتن عامل غیرمطمئن باشد.

تا تکمیل Inventory Scanner و Runtime identity verification، اجرای Python Runtime v2 همچنان ممنوع است.

## 9. پیاده‌سازی مستقل Python Runtime Inventory Scanner

در شاخهٔ `feature/manifest-v2-contract` این اجزا اضافه شده‌اند:

- `ilan-bootstrap/manifest_core/inventory_scanner.py`: کلاس‌های `PythonInventoryScanner`، `InventoryScanResult`، `ScannedFile` و `InventoryScanError`.
- `ilan-bootstrap/tests/test_manifest_inventory_scanner.py`: تست‌های مثبت و منفی مستقل.
- `manifest_core/__init__.py`: Export API جدید.

### رفتار Scanner

1. ابتدا جفت Manifest و Inventory را با Validator نسخهٔ ۲ اعتبارسنجی می‌کند.
2. فقط روی POSIX دارای `O_NOFOLLOW` اجرا می‌شود؛ مسیر Environment باید absolute و normalized باشد.
3. Environment Root و تمام اجزای Scan Root با file descriptor و بدون دنبال‌کردن Symlink باز می‌شوند.
4. پیمایش دایرکتوری‌ها با file descriptor انجام می‌شود؛ Symlink و ورودی غیر-Regular رد می‌شوند.
5. هر فایل واقعی باید در Inventory وجود داشته باشد؛ فایل اضافه رد می‌شود.
6. SHA-256 بایت واقعی هر فایل با Inventory مقایسه می‌شود؛ فایل تغییرکرده رد می‌شود.
7. در پایان هر فایل Inventory باید مشاهده شده باشد؛ فایل مفقود رد می‌شود.
8. نتیجه فقط شامل مسیر، Hash، اندازه و Distribution ID متناظر با رکورد Inventory است.

Scanner فایل‌ها را از طریق مسیرهای دوباره‌گشوده‌شده مصرف نمی‌کند؛ خواندن از FDهای بازشده انجام می‌شود. فایل Hard Link به‌خودی‌خود رد نمی‌شود؛ اما نام اضافهٔ آن در Scan Root، چون در Inventory ثبت نشده، باعث رد می‌شود.

### محدودیت مهم مالکیت Distribution

در این نسخه، `distribution_id` از Inventory امضاشده به نتیجه منتقل می‌شود. Scanner ثابت می‌کند که فایل در مسیر مورد انتظار موجود است و بایت‌هایش با Inventory تطابق دارند؛ اما هنوز مالکیت را مستقلاً از فایل‌های `*.dist-info/RECORD` و metadata توزیع اثبات نمی‌کند.

بنابراین **اثبات مستقل مالکیت Distribution هنوز تکمیل نشده است** و باید در مرحلهٔ جداگانه با بررسی RECORD، نام/نسخهٔ Distribution و تطبیق مسیرها انجام شود. نباید صرف تطابق این Scanner را اثبات مالکیت واقعی تلقی کرد.

### آزمون و نتیجهٔ CI

تست‌ها شامل محیط دقیق معتبر، فایل مفقود، تغییر Hash، فایل اضافه، Symlink، FIFO، Scan Root دارای Symlink و مسیر Root نامعتبر هستند.

GitHub Actions با Python 3.10 روی Commit زیر موفق شد:

`ff8124856aaee1fb4dd13074b7a6d516eb7ba535`

- Workflow run: `49787749406`
- نتیجه: **279 passed in 2.73s**

گزارش CI: https://github.com/retashop2020-boop/program/actions/runs/49787749406

### محدودیت عملیاتی

اسکن، Snapshot اتمیک از کل Environment ایجاد نمی‌کند. برای جلوگیری از تغییر فایل حین اسکن یا بلافاصله پس از آن، Environment باید در تمام مدت اسکن immutable یا تحت قفل انحصاری قابل‌اعتماد باشد و تا زمان مصرف نیز تغییر نکند. Runtime identity verification، اثبات مالکیت از RECORD و اتصال به Finder/Loader هنوز پیاده‌سازی نشده‌اند.

تا تکمیل این مراحل، این Scanner یک مؤلفهٔ مستقل بررسی است و مجوز فعال‌سازی Python Runtime v2 صادر نمی‌کند.

## 10. پیاده‌سازی Distribution Ownership Verifier بر پایهٔ RECORD

در شاخهٔ `feature/manifest-v2-contract` مؤلفهٔ مستقل زیر اضافه شد:

- `ilan-bootstrap/manifest_core/distribution_ownership.py`
- `ilan-bootstrap/tests/test_manifest_distribution_ownership.py`
- Export عمومی API از `manifest_core/__init__.py`

API اصلی:

`DistributionOwnershipVerifier.verify(environment_root, inventory, manifest)`

Verifier ابتدا Manifest و Inventory را اعتبارسنجی می‌کند و سپس Python Inventory Scanner را اجرا می‌کند. پس از آن برای هر External Dependency:

1. دقیقاً یک فایل `.dist-info/RECORD` متعلق به همان `distribution_id` را در Inventory الزام می‌کند.
2. نام و نسخهٔ پوشهٔ `.dist-info` را با نام و نسخهٔ Manifest تطبیق می‌دهد.
3. فایل `METADATA` را از Environment با خواندن امن مبتنی بر FD می‌خواند و Hash آن را دوباره با Inventory تطبیق می‌دهد.
4. فیلدهای `Name` و `Version` در METADATA را با External Dependency تطبیق می‌دهد.
5. RECORD را به‌عنوان UTF-8 CSV با سه ستون Path، Hash و Size تجزیه می‌کند.
6. مسیرهای RECORD را به‌صورت POSIX و فقط به‌صورت lexical resolve می‌کند؛ مسیر مطلق، Backslash، NUL و خروج از ریشهٔ Environment رد می‌شوند.
7. برای تمام فایل‌های غیر-RECORD، Hash از نوع SHA-256 و Size را با خروجی اسکن واقعی تطبیق می‌دهد.
8. سطر خود RECORD باید Hash و Size خالی داشته باشد.
9. مجموعهٔ مسیرهای RECORD باید دقیقاً با مجموعهٔ فایل‌های Inventory منتسب به همان Distribution برابر باشد؛ فایل اضافه، مفقود یا ادعای مالکیت متعارض رد می‌شود.
10. در پایان، تمام فایل‌های Inventory باید دقیقاً از طریق یک RECORD مالکیت مستقل و قابل‌تطبیق داشته باشند.

خواندن RECORD و METADATA با FD، `O_NOFOLLOW`، بررسی Regular File و سقف ۱۶ MiB انجام می‌شود. خروجی شامل نتیجهٔ Inventory Scan و فهرست Distributionهای تأییدشده است.

### محدوده و محدودیت‌های آگاهانه

- این پیاده‌سازی برای هر ورودی غیر-RECORD در RECORD، SHA-256 را الزام می‌کند؛ الگوریتم‌های دیگر یا Hash/Size خالی fail-closed رد می‌شوند.
- فایل RECORD خودش باید یک سطر با Hash و Size خالی داشته باشد.
- مسیرهای RECORD که به فایل‌های نصب‌شده در Scan Root دیگری اشاره کنند فقط در صورتی پذیرفته می‌شوند که پس از resolve امن، در Inventory موجود باشند و Scanner آن‌ها را اسکن کرده باشد.
- فایل‌های امضای جانبی RECORD مانند `RECORD.jws` یا `RECORD.p7s` در این قرارداد اولیه پشتیبانی ویژه ندارند؛ اگر در Inventory باشند ولی در RECORD فهرست نشده باشند، تطبیق مجموعه رد می‌شود.
- مالکیت بر اساس RECORD نصب‌شده و METADATA بررسی می‌شود؛ این کار به‌تنهایی اثبات نمی‌کند که محیط در برابر مهاجم دارای اختیار نوشتن محافظت شده است. Environment همچنان باید در طول اسکن و تا زمان مصرف immutable یا تحت قفل انحصاری قابل‌اعتماد بماند.
- تطبیق محتوای Wheel با فایل‌های نصب‌شده در سطح استخراج کامل Wheel هنوز مرحلهٔ مستقلی است؛ این Verifier مالکیت را بر اساس RECORD نصب‌شده بررسی می‌کند و Wheel را دوباره نصب یا اجرا نمی‌کند.

### آزمون و نتیجهٔ CI

تست‌ها تأیید RECORD و METADATA معتبر، فایل ثبت‌نشده، Size نادرست، هویت METADATA نادرست، مسیر خارج از Environment و الگوریتم Hash غیرمجاز را پوشش می‌دهند.

GitHub Actions با Python 3.10 روی Commit زیر موفق شد:

`6e875df3aa1783ab8ee846c7caf2a33608f80c44`

- Workflow run: `49788474430`
- نتیجه: **285 passed in 1.75s**

گزارش CI: https://github.com/retashop2020-boop/program/actions/runs/49788474430

این مؤلفه همچنان مستقل است؛ Runtime Identity Verification و اتصال به Runtime/Finder/Loader هنوز انجام نشده‌اند.

## 11. پیاده‌سازی مستقل Python Runtime Identity Verification

در شاخهٔ `feature/manifest-v2-contract` مؤلفهٔ مستقل زیر اضافه شد:

- `ilan-bootstrap/manifest_core/runtime_identity.py`
- `ilan-bootstrap/tests/test_manifest_runtime_identity.py`
- Export API از `manifest_core/__init__.py`

API اصلی:

`RuntimeIdentityVerifier.verify(manifest)`

Verifier ابتدا Manifest v2 را با Validator موجود اعتبارسنجی می‌کند؛ سپس هویت Interpreter جاری را مستقیماً از Runtime فعال می‌خواند و شش فیلد را با `python_runtime.identity` مقایسه می‌کند:

| Manifest field | منبع واقعی |
|---|---|
| `implementation` | `platform.python_implementation()` |
| `version` | `platform.python_version()` |
| `cache_tag` | `sys.implementation.cache_tag` |
| `sys_platform` | `sys.platform` |
| `machine` | `platform.machine()` |
| `soabi` | `sysconfig.get_config_var("SOABI")` |

اگر هر مقدار موجود نباشد، یا هر یک از شش مقدار با Manifest تفاوت داشته باشد، Verification با خطای مشخص و فهرست تمام اختلاف‌ها متوقف می‌شود. در حالت موفق، نتیجهٔ immutable شامل Runtime ID، Environment ID و Snapshot هویت مشاهده‌شده برگردانده می‌شود.

### آزمون و نتیجهٔ CI

تست‌ها تطبیق کامل، اختلاف مستقل هر شش فیلد، گزارش هم‌زمان چند اختلاف، رد Manifest نامعتبر پیش از خواندن Runtime و نبود SOABI را پوشش می‌دهند.

GitHub Actions با Python 3.10 روی Commit زیر موفق شد:

`39b51a7e60b3467b1e12c4f85214b95653405e05`

- Workflow run: `49789117036`
- نتیجه: **295 passed in 2.18s**

گزارش CI: https://github.com/retashop2020-boop/program/actions/runs/49789117036

### قرارداد اعتماد و محدودیت‌ها

- این تابع باید با Manifestای فراخوانی شود که قبلاً توسط Release Verifier v2 از Release امضاشده تأیید شده است؛ اعتبارسنجی Schema به‌تنهایی جایگزین بررسی امضا نیست.
- پیاده‌سازی فعلی فقط CPython را پشتیبانی می‌کند، مطابق Schema فعلی Manifest v2.
- هویت Interpreter جاری را بررسی می‌کند؛ به‌تنهایی اثبات نمی‌کند که مسیر executable یا prefix متعلق به Environment مورد انتظار است، و فایل‌های Environment را اسکن نمی‌کند. اسکن Inventory و مالکیت Distribution مراحل جداگانه‌اند.
- این مؤلفه Runtime را راه‌اندازی نمی‌کند، Finder/Loader را نصب نمی‌کند و هیچ تنظیم Interpreter یا Environment را تغییر نمی‌دهد.

تا زمانی که Release Verification، Runtime Identity Verification، Inventory Scan و Distribution Ownership Verification در ترتیب مورد توافق به‌صورت یکپارچه و تحت کنترل تغییرناپذیری Environment اجرا نشده‌اند، این مرحله مجوز فعال‌سازی Runtime v2 نیست.



## 12. پیاده‌سازی مستقل Python Runtime Preflight Orchestrator

در شاخهٔ `feature/manifest-v2-contract` مؤلفهٔ یکپارچه‌ساز مستقل اضافه شد:

- `ilan-bootstrap/manifest_core/preflight.py`: کلاس‌های `PythonRuntimePreflight`، `PythonRuntimePreflightResult` و `PreflightVerificationError`.
- `ilan-bootstrap/tests/test_manifest_preflight.py`: آزمون ترتیب مراحل و توقف در نخستین شکست.
- `manifest_core/__init__.py`: Export عمومی APIهای Runtime Identity و Preflight.

API اصلی:

`PythonRuntimePreflight.verify(release_root, trusted_keys, environment_root, now=None)`

ترتیب کنترل‌ها:

1. **Release Verification:** اجرای `ReleaseVerifierV2`؛ Manifest، امضا، Trust، مجموعهٔ فایل‌ها، Artifactها و Inventory باید معتبر باشند. فقط خروجی `VerifiedReleaseV2` مبنای مراحل بعدی است.
2. **Runtime Identity:** اجرای `RuntimeIdentityVerifier` روی Manifest تأییدشده؛ هویت Interpreter جاری باید با هر شش مشخصهٔ Manifest برابر باشد.
3. **Inventory Scan:** `DistributionOwnershipVerifier` ابتدا `PythonInventoryScanner` را روی Environment اجرا می‌کند؛ فایل مفقود/اضافه/تغییرکرده، Symlink و ورودی غیر-Regular باعث رد می‌شود.
4. **Distribution Ownership:** پس از موفقیت Scan، همان Verifier، RECORD و METADATA هر Distribution را با Inventory و Manifest تطبیق می‌دهد و مالکیت یکتای همهٔ فایل‌ها را الزام می‌کند.

Scanner درون Distribution Ownership Verifier اجرا می‌شود؛ بنابراین اسکن دوباره و غیرضروری انجام نمی‌شود. نتیجهٔ Preflight، Release تأییدشده، هویت Runtime، نتیجهٔ Inventory Scan و مالکیت Distributionها را کنار هم نگه می‌دارد.

### Fail-Closed و مرز فعال‌سازی

- هر مرحله در نخستین خطا متوقف می‌شود؛ مراحل بعدی اجرا نمی‌شوند.
- `PreflightVerificationError.stage` مرحلهٔ شکست‌خورده را مشخص می‌کند.
- خروجی فقط در صورت موفقیت تمام مراحل ساخته می‌شود.
- این Orchestrator هیچ Runtime، Finder یا Loader را فعال نمی‌کند؛ هیچ ماژول Ilan را Import نمی‌کند و هیچ فایل یا تنظیم Environment را تغییر نمی‌دهد.
- این نتیجه مجوز اجرای کد محسوب نمی‌شود؛ مصرف‌کنندهٔ آینده همچنان باید فقط از بایت‌های `VerifiedReleaseV2` استفاده کند و Environment/Release را در طول Verify و مصرف immutable یا تحت قفل انحصاری قابل‌اعتماد نگه دارد.

### آزمون‌ها

تست‌ها ترتیب دقیق مراحل و Fail-Closed را در شکست Release، Runtime Identity و مرحلهٔ Inventory/Ownership بررسی می‌کنند. آزمون‌ها از وابستگی‌های تزریقی استفاده می‌کنند تا بدون ساخت Release امضاشده یا تغییر Environment واقعی، رفتار Orchestrator را جداگانه بسنجند.

GitHub Actions با Python 3.10 روی Commit زیر موفق شد:\n\n`75250427050bccd8aa4db5c3cb59e84358d66c25`\n\n- Workflow run: `49789779679`\n- نتیجه: **300 passed in 1.65s**\n\nگزارش CI: https://github.com/retashop2020-boop/program/actions/runs/49789779679


## 13. Runtime Identity Path Binding و قرارداد Runtime Activation Gate

### 13.1. هویت Interpreter و Environment

هویت Python Runtime در Manifest v2 اکنون علاوه بر implementation، version، cache_tag، sys_platform، machine و SOABI شامل دو مسیر Canonical مطلق POSIX نیز هست:

- `executable`: مسیر واقعی فایل اجرایی Interpreter پس از `realpath`.
- `prefix`: مسیر واقعی `sys.prefix` پس از `realpath`.

Verifier وجود فایل اجرایی Regular و Prefix از نوع Directory را کنترل می‌کند. مسیرها باید مطلق، نرمال‌شده و بدون مؤلفه‌های خالی، `.` یا `..` باشند. این دو فیلد تحت امضای Manifest v2 قرار دارند. قرارداد فعلی برای Runtimeهای POSIX است؛ Inventory Scanner نیز به POSIX و `O_NOFOLLOW` نیاز دارد.

### 13.2. اتصال Environment Scan به sys.prefix

پس از Inventory و Ownership، Preflight الزام می‌کند که مسیر Canonical اسکن‌شده دقیقاً با `RuntimeIdentityVerification.identity.prefix` برابر باشد و Environment ID نیز با Runtime یکسان باشد. اختلاف مسیر، حتی اگر محتویات دو محیط مشابه باشد، با مرحلهٔ `environment_binding` رد می‌شود.

### 13.3. Runtime Activation Gate

فایل `ilan-bootstrap/manifest_core/activation_gate.py` قرارداد تحویل امن به Finder/Loader آینده را تعریف می‌کند:

- `RuntimeActivationGate.authorize(preflight_result)` فقط `PythonRuntimePreflightResult` کامل و دارای `VerifiedReleaseV2` را می‌پذیرد.
- هویت Interpreter را دوباره بررسی می‌کند تا تغییر هویت بین Preflight و Handoff رد شود.
- Runtime ID و Environment ID و Scan Root را دوباره به Manifest و Prefix پیوند می‌دهد.
- یک `RuntimeActivationGrant` یک‌بارمصرف صادر می‌کند؛ Grant فقط از خود Gate قابل صدور است.
- `claim()` فقط یک بار Bundle را تحویل می‌دهد.
- `VerifiedRuntimeBundle` فقط بایت‌های `VerifiedArtifact.content` را در Mappingهای immutable نگه می‌دارد؛ هیچ مسیر Release یا API بازکردن مجدد فایل را در اختیار Loader قرار نمی‌دهد.
- Module و Resource فقط از Mappingهای صریح Manifest قابل دریافت‌اند؛ نام اعلام‌نشده رد می‌شود.

این Gate هنوز Finder یا Loader را نصب نمی‌کند، هیچ Importای انجام نمی‌دهد و هیچ کدی را اجرا نمی‌کند. Bundle صرفاً قرارداد ورودی Loader آینده است. مصرف‌کنندهٔ آینده باید بایت‌ها را مستقیماً از `read_module` و `read_resource` دریافت کند و هرگز مسیر Release را دوباره باز نکند.

### 13.4. آزمون‌ها و محدودیت‌ها

تست‌ها تطبیق و عدم تطبیق executable/prefix، مسیرهای غیر Canonical، اتصال Environment Scan به sys.prefix، رد Preflight ناقص، بازبینی دوبارهٔ هویت، Grant یک‌بارمصرف، immutable بودن Artifact mapping و رد Module/Resource اعلام‌نشده را پوشش می‌دهند.

این Gate مرز امنیتی در برابر کد مخرب درون همان Process نیست؛ Python objectها و ماژول‌های داخلی Process را نمی‌توان در برابر کدی که قبلاً کنترل اجرای Process را دارد، به‌عنوان Sandbox تلقی کرد. Runtime و Finder/Loader واقعی، کنترل preloaded `sys.modules`، محدودسازی `sys.meta_path` و سیاست Import هنوز باید جداگانه طراحی و پیاده‌سازی شوند.


### 13.5. نتیجهٔ CI برای Runtime Path Binding و Activation Gate

GitHub Actions با Python 3.10 روی Commit زیر موفق شد:

`36bfcc7b5433a4e8850c22272cd667a98163dde0`

- Workflow run: `49791518839`
- نتیجه: **318 passed in 2.02s**
- گزارش: https://github.com/retashop2020-boop/program/actions/runs/49791518839

آزمون‌ها علاوه بر موارد بالا، مصرف هم‌زمان Grant را نیز بررسی می‌کنند و تضمین می‌کنند فقط یک Thread بتواند آن را Claim کند.


## 14. Verified Python Module Finder و Loader

در این مرحله، Finder و Loader مستقل بر پایهٔ `VerifiedRuntimeBundle` اضافه شدند:

- `ilan-bootstrap/manifest_core/verified_import.py`: دو کلاس `VerifiedModuleFinder` و `VerifiedModuleLoader` و خطای `VerifiedModuleLoadError`.
- `ilan-bootstrap/tests/test_manifest_verified_import.py`: آزمون بارگذاری بایت‌های تأییدشده، Package و Relative Import، جلوگیری از Fallback، تعارض `sys.modules` و پاک‌سازی Import ناموفق.
- `VerifiedRuntimeBundle.package_names`: فهرست immutable نام Packageها که Gate مستقیماً از رکوردهای نوع `package` در Manifest استخراج می‌کند.

### 14.1. قرارداد Finder

- Finder فقط نام‌های ثبت‌شده در `module_artifacts` را از Bundle می‌پذیرد.
- تمام Top-level namespaceهای Ilan که در Bundle حضور دارند رزرو می‌شوند.
- اگر نامی زیر namespace رزروشده درخواست شود ولی در Manifest اعلام نشده باشد، Finder فوراً `ModuleNotFoundError` می‌دهد؛ بنابراین جست‌وجو به Finderهای عادی بعدی واگذار نمی‌شود.
- پیش از نصب، هر ورودی موجود در `sys.modules` که با namespace رزروشده تعارض داشته باشد رد می‌شود.
- نصب در ابتدای `sys.meta_path` انجام می‌شود. نصب هیچ تغییری در `sys.path` یا `sys.path_hooks` نمی‌دهد.
- Parent هر ماژول تو در تو باید خودش Package اعلام‌شده باشد؛ Namespace Package پشتیبانی نمی‌شود.
- نصب مجدد همان Finder idempotent است و تعارض با Finder تأییدشدهٔ دیگری برای namespace مشترک رد می‌شود.

### 14.2. قرارداد Loader

- Loader فقط `VerifiedRuntimeBundle.read_module()` را می‌خواند.
- بایت‌ها مستقیماً با `compile()` کامپایل و اجرا می‌شوند؛ هیچ `SourceFileLoader`، مسیر Release یا بازخوانی فایل‌سیستمی استفاده نمی‌شود.
- `ModuleSpec.origin` و `module.__file__` از URI منطقی `verified://<build_id>/<artifact_id>` استفاده می‌کنند.
- Packageها با `submodule_search_locations=[]` تعریف می‌شوند تا Relative Import از طریق Finder کنترل‌شده ادامه یابد.
- اگر اجرای ماژول شکست بخورد، رفتار استاندارد import machinery پایتون، ماژول ناموفق را از `sys.modules` پاک می‌کند؛ Loader خودش ورودی‌های نامرتبط را حذف نمی‌کند.
- Resourceها از API بایت‌محور Bundle دریافت می‌شوند؛ این مرحله برای آن‌ها مسیر فایل‌محور یا Finder جداگانه‌ای ایجاد نمی‌کند.

### 14.3. مرزهای امنیتی و محدودیت‌ها

این مؤلفه‌ها به‌تنهایی Runtime را فعال نمی‌کنند. مصرف‌کننده باید ابتدا Preflight را کامل کند، از Activation Gate یک Grant بگیرد و Bundle را Claim کند؛ سپس Finder را نصب کند. هیچ اتصال به `main.py` یا مسیر Startup انجام نشده است.

Finder فقط namespaceهای Ilan را مدیریت می‌کند؛ Standard Library و External Dependencies همچنان تابع سیاست Runtime و Environment هستند و این پیاده‌سازی هنوز Import Policy کامل آن دو منبع یا محدودسازی جامع `sys.meta_path` را اعمال نمی‌کند. همچنین تغییر عمدی `sys.modules` توسط کدی که از قبل در همان Process اجرا می‌شود، قابل مهار توسط Finder نیست. این معماری Sandbox نیست.

### 14.4. آزمون‌ها

آزمون‌ها بارگذاری دقیق بایت‌های Bundle، URI منطقی، Relative Import در Package، جلوگیری از واگذاری نام اعلام‌نشده به Finder بعدی، تعارض `sys.modules`، الزام Parent Package، حذف ماژول پس از شکست اجرا و Uninstall محدود به Finder خود را بررسی می‌کنند.


### 14.5. Gate-issued Bundle provenance

برای جلوگیری از ساخت یک Bundle دست‌ساز با بایت‌های دلخواه، ساخت مستقیم `VerifiedRuntimeBundle` بدون Authority داخلی Gate رد می‌شود. `RuntimeActivationGate` تنها صادرکنندهٔ Bundle است و `VerifiedModuleLoader` فقط Bundle صادرشده از Gate را می‌پذیرد. این کنترل، مسیر معمول ساخت Bundle جعلی را می‌بندد؛ با این حال مرز امنیتی در برابر کد مخربِ از قبل اجراشده در همان Process محسوب نمی‌شود.

### 14.6. نتیجهٔ CI برای Verified Finder و Loader

GitHub Actions با Python 3.10 روی Commit زیر موفق شد:

`36f83476187679f919a0abfd1bdb683d4a732ee0`

- Workflow run: `49793608691`
- نتیجه: **326 passed in 2.86s**
- گزارش: https://github.com/retashop2020-boop/program/actions/runs/49793608691

تست‌ها علاوه بر Import و Fallback، Gate-issued Bundle provenance و رد ساخت مستقیم Bundle را نیز بررسی می‌کنند.


## 15. Verified Python Import Policy

### 15.1. API و ورودی

فایل جدید:

- `ilan-bootstrap/manifest_core/import_policy.py`
- `ilan-bootstrap/tests/test_manifest_verified_import.py` (آزمون‌های Import Policy)

API عمومی:

- `VerifiedImportPolicyFinder(bundle, module_finder)`
- `VerifiedImportPolicyFinder.install()`
- `VerifiedImportPolicyFinder.uninstall()`
- `ImportPolicyError`

Activation Gate اکنون در `VerifiedRuntimeBundle` این داده‌های immutable را نیز قرار می‌دهد:

- `stdlib_allowlist`: نام‌های Top-level مجاز Standard Library.
- `external_import_owners`: نگاشت نام Import به شناسهٔ Distribution.
- `external_file_hashes`: نگاشت مسیر Inventory به Distribution ID و SHA-256 اسکن‌شده.
- `external_search_paths`: Scan Rootهای Environment که برای جست‌وجوی External Dependency مجازند.
- `environment_prefix`: Prefix تأییدشدهٔ Interpreter.

### 15.2. سه منبع Import

1. **Ilan:** Policy درخواست را مستقیماً به همان `VerifiedModuleFinder` متصل به Bundle واگذار می‌کند. اگر Finder نصب نباشد، Import در Namespace رزروشده رد می‌شود. هیچ Finder عادی جایگزین آن نمی‌شود.
2. **Standard Library:** نام Top-level باید در `stdlib_allowlist` باشد و با فهرست Standard Library/Builtinهای همان Interpreter شناخته شود. Builtin و Frozen از Importer متناظر Python دریافت می‌شوند؛ سایر Moduleها فقط از `stdlib`، `platstdlib` و مسیر Extension استاندارد متعلق به همان Interpreter resolve می‌شوند. Namespace Package یا Origin خارج از این ریشه‌ها رد می‌شود.
3. **External Dependencies:** نام Top-level باید در `import_names` یکی از Dependencyهای Manifest باشد. جست‌وجو فقط از Scan Rootهای ثبت‌شده در Bundle انجام می‌شود. فایل باید در Inventory موجود و به همان Distribution منتسب باشد؛ مالکیت آن قبلاً با RECORD/METADATA تأیید شده است. هنگام Import، فایل با مسیر نسبی زیر Environment و FDهای `O_NOFOLLOW` باز می‌شود، Regular بودن و سقف ۱۶ MiB کنترل می‌شود، SHA-256 دوباره با Inventory تطبیق داده می‌شود و سپس دقیقاً همان بایت‌های خوانده‌شده با `compile()` اجرا می‌شوند.

هر نام Import خارج از این سه منبع، Fail-Closed با `ModuleNotFoundError` رد می‌شود. External Dependency نمی‌تواند نام Standard Library شناخته‌شده را تصاحب کند و تعارض نام با Namespaceهای Ilan نیز رد می‌شود.

### 15.3. ترتیب نصب و حفاظت از Meta Path

- `VerifiedModuleFinder` باید ابتدا نصب شده باشد.
- Policy در ابتدای `sys.meta_path` نصب می‌شود و تمام درخواست‌های Import آینده را قبل از Finderهای دیگر بررسی می‌کند.
- برای Namespaceهای Ilan، Policy مستقیماً Finder تأییدشده را صدا می‌زند؛ بنابراین حتی تغییر ترتیب Finderهای بعدی باعث Fallback نمی‌شود.
- حذف Policy تا زمانی که Finder Ilan نصب است ممنوع است. ابتدا باید Finder حذف شود؛ Policy تا آن لحظه همچنان Namespace Ilan را Fail-Closed نگه می‌دارد.
- `sys.path` و `sys.path_hooks` تغییر نمی‌کنند؛ برای Standard Library و External Dependency، جست‌وجوی Top-level با ریشه‌های کنترل‌شده انجام می‌شود.
- اگر Namespace یک External Dependency از قبل در `sys.modules` بارگذاری شده باشد، نصب Policy رد می‌شود.

### 15.4. محدودیت‌های صریح

- در این نسخه فقط External Moduleهای Pure-Python با پسوند `.py` پشتیبانی می‌شوند. Extensionهای باینری مانند `.so` و `.pyd` و Namespace Packageها رد می‌شوند؛ برای آن‌ها قرارداد جداگانهٔ مصرف و تمامیت لازم است.
- Standard Library از ریشه‌های متعلق به Interpreter جاری خوانده می‌شود و فایل‌های آن جداگانه در Inventory امضاشدهٔ Environment ثبت نشده‌اند؛ اعتماد به نصب و تمامیت خود Interpreter همچنان لازم است.
- Importهایی که پیش از نصب Policy در `sys.modules` حاضرند، با این Finder قابل رهگیری یا پس‌گرفتن نیستند. در این نسخه تعارض Namespaceهای External از قبل بارگذاری‌شده رد می‌شود؛ مدیریت جامع ماژول‌های از قبل بارگذاری‌شدهٔ Standard Library باید پیش از اتصال تولیدی و با تعریف Bootstrap baseline تکمیل شود.
- کدی که پس از نصب، عمداً `sys.meta_path` یا `sys.modules` را در همان Process تغییر دهد، خارج از تضمین این Policy است. این مؤلفه Sandbox نیست.
- فایل‌های Resource در این مرحله از طریق Import Policy باز نمی‌شوند؛ API بایت‌محور Resource در `VerifiedRuntimeBundle` همچنان مسیر مورد اعتماد Ilan است.

### 15.5. آزمون و CI

آزمون‌ها Allowlist کتابخانهٔ استاندارد، رد نام ناشناخته، جلوگیری از Shadowing استاندارد، Import بستهٔ خارجی Pure-Python و زیرماژول آن، تطبیق Hash در لحظهٔ Import، رد تغییر بایت پس از Preflight، جلوگیری از Fallback Finder عادی، ترتیب نصب/حذف و پیوند شواهد Import Policy به Activation Bundle را پوشش می‌دهند.

GitHub Actions با Python 3.10 روی Commit زیر موفق شد:

`f7e7f0770a1bdebfc4afdae98129ad896a4e5376`

- Workflow run: `49796322363`
- نتیجه: **333 passed in 2.31s**
- گزارش: https://github.com/retashop2020-boop/program/actions/runs/49796322363

### 15.6. مرز تغییرات

این مرحله فقط Import Policy مستقل را اضافه می‌کند. `main.py`، Startup، Runtime تولیدی، کلیدها و venv واقعی تغییر نکردند؛ Policy یا Finder در مسیر تولید نصب نشده‌اند و هیچ شاخه‌ای Merge نشده است.


### 15.7. Bootstrap baseline و تصمیم نهایی برای انواع Import

Gate هنگام صدور `VerifiedRuntimeBundle` یک Snapshot immutable از Mapping فعلی `sys.modules` در فیلد `bootstrap_modules` ثبت می‌کند. این Snapshot، نام‌ها و هویت Object ماژول‌های حاضر در لحظهٔ صدور را نگه می‌دارد؛ کپی عمیق یا تضمین immutable بودن State داخلی ماژول‌ها نیست.

هنگام نصب Policy:

- هر Entry ثبت‌شده باید همچنان دقیقاً به همان Object در `sys.modules` اشاره کند؛ حذف یا جایگزینی هر Entry باعث رد نصب می‌شود.
- هر Module تازه‌واردشده پس از صدور Gate، فارغ از Namespace آن، باعث رد نصب می‌شود. همچنین اگر در Snapshot اولیه نامی از Namespaceهای رزروشدهٔ Ilan یا External Dependency حاضر باشد، نصب Policy رد می‌شود؛ این دو منبع باید فقط پس از نصب Policy وارد شوند. ماژول‌های Standard Library حاضر در Snapshot به‌عنوان بخشی از Bootstrap baseline پذیرفته می‌شوند.
- این baseline یک **مرز اعتماد Bootstrap** است: تمام ماژول‌های حاضر در Snapshot از قبل در Process بارگذاری شده‌اند و هویت آن‌ها در زمان Handoff حفظ می‌شود. سلامت کد یا State داخلی آن‌ها را اثبات نمی‌کند. بنابراین Gate باید پیش از اجرای کد غیرقابل‌اعتماد و در Process تحت کنترل اجرا شود. این مکانیزم Sandbox یا دفاع در برابر کد مخربِ از قبل اجراشده نیست.

### 15.8. دامنهٔ Standard Library و انواع پشتیبانی‌نشده

- مجوز هر نام Top-level در `stdlib_allowlist`، کل زیردرخت آن را نیز مجاز می‌کند؛ از جمله زیرماژول‌های داخلی/خصوصی که ممکن است برای اجرای همان Package لازم باشند. این مجوز به معنای مجاز بودن نام‌های Top-level دیگر نیست.
- تمام زیرماژول‌ها همچنان باید از ریشه‌های Standard Library یا مسیر Extension متعلق به همان Interpreter resolve شوند؛ Origin خارج از این ریشه‌ها و Namespace Package رد می‌شود.
- External Dependency در این نسخه فقط Package/Moduleهای Pure-Python با فایل‌های `.py` و مالکیت Inventory تأییدشده را پشتیبانی می‌کند. Extensionهای باینری `.so` و `.pyd` عمداً پشتیبانی نمی‌شوند و پیش از Load رد می‌شوند.
- External Namespace Packageها نیز رد می‌شوند؛ Package خارجی باید مرز مالکیت روشن و فایل `__init__.py` ثبت‌شده داشته باشد. پشتیبانی احتمالی از Native Extension یا Namespace Package نیازمند قرارداد جداگانه برای مالکیت، Hash، بارگذاری و جلوگیری از Fallback است.

آزمون‌های جدید، جایگزینی ماژول Bootstrap، تزریق هر نوع ماژول پس از صدور Gate، رد Ilan/External از پیش بارگذاری‌شده، resolve زیرماژول خصوصی Standard Library، رد External Namespace Package و رد Extension باینری را پوشش می‌دهند. GitHub Actions با Python 3.10 روی Commit کد `e9d154f5dc3795262eed03b612572c08d06be870` موفق شد:

- Workflow run: `49802588987`
- نتیجه: **340 passed in 1.90s**
- گزارش: https://github.com/retashop2020-boop/program/actions/runs/49802588987

## 15.9. Runtime Activation Lifecycle

در شاخهٔ `feature/manifest-v2-contract` هماهنگ‌کنندهٔ مستقل چرخهٔ عمر اضافه شده است:

- `ilan-bootstrap/manifest_core/activation_lifecycle.py`
- `ilan-bootstrap/tests/test_manifest_activation_lifecycle.py`
- API: `RuntimeActivationLifecycle(grant)`، سپس `install()` و `close()`.

### ترتیب فعال‌سازی

1. Preflight و صدور Grant توسط Gate باید پیش از ساخت Lifecycle و خارج از این کلاس انجام شده باشد.
2. ماژول Lifecycle باید پیش از صدور Grant/گرفتن Snapshot مربوط به Gate وارد شود؛ در زمان Import، تنظیمات lazy مربوط به `sysconfig` resolve می‌شوند تا ماژول‌های آن در Bootstrap baseline حضور داشته باشند.
3. `install()` فقط در Thread اصلی و زمانی مجاز است که هیچ Thread دیگری فعال نباشد. این شرط باید پیش از مصرف Grant برقرار باشد.
4. Grant یک‌بار مصرف Claim می‌شود؛ سپس Finder ساخته و نصب می‌شود و بعد Import Policy نصب می‌شود.
5. نصب فقط وقتی موفق اعلام می‌شود که هر دو Hook واقعاً در `sys.meta_path` حاضر باشند و Policy در جایگاه صفر قرار گرفته باشد.

### Rollback و بستن

- در شکست نصب Policy، Finder ابتدا حذف می‌شود و سپس Policy؛ در طول این ترتیب Policy همچنان Namespace ایلان را Fail-Closed نگه می‌دارد.
- در `close()` نیز ابتدا Finder و سپس Policy حذف می‌شوند. حذف Policy در حالی که Finder جفت‌شده هنوز نصب است، مجاز نیست.
- اگر پاک‌سازی کامل نشود، وضعیت `FAILED_CLOSED` باقی می‌ماند و خطا گزارش می‌شود؛ Lifecycle موفقیت کاذب اعلام نمی‌کند. پس از رفع علت، `close()` قابل تلاش مجدد است.
- Grant مصرف‌شده حتی پس از بستن Lifecycle قابل استفادهٔ مجدد نیست؛ چرخهٔ تازه به Preflight و Grant تازه نیاز دارد.

### وضعیت‌ها و محدودیت اجرایی

وضعیت‌ها عبارت‌اند از `NEW`، `PREPARED`، `FINDER_INSTALLED`، `ACTIVE`، `STOPPING`، `CLOSED` و `FAILED_CLOSED`. وضعیت `installed` با بررسی واقعی Hookها محاسبه می‌شود، نه صرفاً با اتکا به پرچم داخلی.

کنترل `threading.active_count() == 1` یک پیش‌شرط محافظه‌کارانه برای Bootstrap تک‌ریسمانی است؛ این بررسی قفل سراسری برای جلوگیری از ایجاد Thread جدید پس از لحظهٔ بررسی نیست. بنابراین فراخواننده باید تضمین کند تا پایان نصب هیچ Thread دیگری راه‌اندازی نمی‌شود و Import هم‌زمان رخ نمی‌دهد. این Lifecycle Sandbox نیست و نباید پس از شروع Workerها یا اجرای کد غیرقابل‌اعتماد فعال شود.

این مرحله فقط هماهنگ‌کننده و آزمون‌های آن را اضافه می‌کند؛ `main.py`، Startup، Runtime تولیدی، کلیدها و venv واقعی تغییر نکرده‌اند و هیچ شاخه‌ای Merge نشده است.
