# تقرير محادثات واتساب

وكيل على Claude Managed Agents يقرأ ملف محادثات واتساب المصدر من منصة واتسابلاين، ويكتب تقريرا إداريا بالعربية (report.docx) عن جميع المحادثات: الأعداد، وأزمنة الرد، والمواضيع، والمحادثات بلا رد، ونبرة العملاء، والتوصيات. أرقام الهواتف تظهر مقنعة في التقرير.

تستضيف Anthropic الوكيل والحاوية التي يعمل فيها. الخدمة في مرحلة تجريبية (beta)، وتحسب تكلفة وقت تشغيل الجلسة إضافة إلى الرموز، ويحفظ سجل الجلسات إلى أن تحذفه.

## الإعداد (مرة واحدة)

1. ثبت `ant` بالإصدار 2.18.0 أو أحدث (https://github.com/anthropics/anthropic-cli/releases) و `uv`.
2. سجل الدخول: `ant auth login`، أو عرف `ANTHROPIC_API_KEY`.
3. أنشئ الوكيل والبيئة:

```sh
ant apply --dry-run -v agents/whatsapp-report.md environments/whatsapp-report.yaml
ant apply agents/whatsapp-report.md environments/whatsapp-report.yaml
```

يكتب الأمر الثاني المعرفات في `claude-lock.json`. احفظ هذا الملف في المستودع، فبدونه ينشئ `ant apply` التالي نسخة مكررة.

4. ثبت الحزم: `uv sync`

## تشغيل تقرير

1. صدر المحادثات من واتسابلاين إلى ملف (CSV أو Excel أو JSON أو نص).
2. شغل:

```sh
export AGENT_ID=$(jq -r '.resources["./agents/whatsapp-report.md"].id' claude-lock.json)
export ENVIRONMENT_ID=$(jq -r '.resources["./environments/whatsapp-report.yaml"].id' claude-lock.json)
uv run whatsapp-report chats.csv --period "ديسمبر 2026" --budget-usd 10
```

يطبع الأمر رابط الجلسة لمتابعتها مباشرة في Console، ثم يحفظ التقرير في `reports/<معرف الجلسة>/report.docx`.

- `--budget-usd`: سقف إنفاق الجلسة بالدولار (الافتراضي 10). عند بلوغه تتوقف الجلسة مؤقتا.
- إذا طلب الوكيل إذنا لاستدعاء أداة، يسألك الأمر في الطرفية. بدون طرفية يرفض الطلب.

## تعديل معايير التقرير

المعايير التي يقيم بها التقرير في `RUBRIC` داخل `reporter/report.py`، وتعليمات الوكيل في `agents/whatsapp-report.md`. بعد تعديل ملف الوكيل شغل `ant apply` مرة أخرى.

## الاختبارات

```sh
uv run pre-commit run -a
```
