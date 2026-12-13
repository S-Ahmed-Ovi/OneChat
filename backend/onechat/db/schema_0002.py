"""Seed data: default plans and data-processing notice v1 (reversible)."""

NOTICE_V1_EN = (
    "How OneChat processes your knowledge base. To answer your visitors, OneChat sends parts of your documents, "
    "FAQs and visitors' questions to AI service providers: an embedding service (to index and search your content) "
    "and a language model (to write answers). Your files are stored on OneChat's server. We choose provider options "
    "that do not use your data to train their models and that limit retention wherever the provider offers them; the "
    "current providers and their settings are listed in your dashboard under Privacy. Enterprise plans can use private "
    "processing: indexing, search ranking and OCR then run on OneChat's own server, and only the final answer step uses "
    "a language model provider."
)
NOTICE_V1_BN = (
    "OneChat কীভাবে আপনার তথ্য প্রক্রিয়া করে। আপনার ভিজিটরদের উত্তর দিতে OneChat আপনার নথি, FAQ ও ভিজিটরদের প্রশ্নের "
    "অংশবিশেষ AI সেবাদাতাদের কাছে পাঠায়: একটি এমবেডিং সেবা (আপনার কনটেন্ট সূচিবদ্ধ ও খোঁজার জন্য) এবং একটি ভাষা মডেল "
    "(উত্তর লেখার জন্য)। আপনার ফাইল OneChat-এর সার্ভারে সংরক্ষিত থাকে। যেখানে সেবাদাতা সুযোগ দেয়, সেখানে আমরা এমন "
    "অপশন বেছে নিই যাতে আপনার তথ্য দিয়ে মডেল প্রশিক্ষণ না হয় এবং সংরক্ষণ সীমিত থাকে; বর্তমান সেবাদাতা ও তাদের সেটিংস "
    "ড্যাশবোর্ডের Privacy অংশে দেখানো আছে। এন্টারপ্রাইজ প্ল্যানে প্রাইভেট প্রসেসিং পাওয়া যায়: তখন সূচিকরণ, সার্চ "
    "র‍্যাংকিং ও OCR OneChat-এর নিজস্ব সার্ভারে চলে, শুধু শেষ উত্তর লেখার ধাপে ভাষা মডেল ব্যবহৃত হয়।"
)

MB = 1024 * 1024

# code, name, monthly_messages, max_documents, max_storage_bytes, max_file_bytes, web_sources, pages/crawl,
# cache ttl, rpm, concurrent, retention days, private, price (BDT minor units, display only)
PLANS = [
    ("free", "Free", 500, 10, 100 * MB, 10 * MB, 1, 50, 86400, 30, 3, 30, False, 0),
    ("starter", "Starter", 5000, 50, 1024 * MB, 50 * MB, 2, 200, 86400, 60, 5, 90, False, 150000),
    ("growth", "Growth", 25000, 300, 5 * 1024 * MB, 50 * MB, 5, 1000, 3 * 86400, 120, 10, 180, False, 490000),
    ("enterprise", "Enterprise", 100000, 2000, 20 * 1024 * MB, 50 * MB, 20, 5000, 7 * 86400, 300, 20, 365, True, None),
]


def _q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _plan_rows() -> str:
    rows = []
    for (code, name, msgs, docs, storage, filemax, ws, pages, ttl, rpm, cc, ret, private, price) in PLANS:
        rows.append(
            f"({_q(code)}, {_q(name)}, {msgs}, {docs}, {storage}, {filemax}, {ws}, {pages}, {ttl}, {rpm}, {cc}, {ret}, "
            f"{'true' if private else 'false'}, {'NULL' if price is None else price})"
        )
    return ",\n  ".join(rows)


UPGRADE = f"""
INSERT INTO plans (code, name, monthly_messages, max_documents, max_storage_bytes, max_file_bytes, max_web_sources,
                   max_pages_per_crawl, answer_cache_ttl_s, rate_limit_rpm, max_concurrent_chats,
                   message_retention_days, allows_private_processing, price_minor)
VALUES
  {_plan_rows()};
INSERT INTO processing_notices (version, body_en, body_bn) VALUES (1, {_q(NOTICE_V1_EN)}, {_q(NOTICE_V1_BN)});
"""

DOWNGRADE = """
DELETE FROM processing_notices WHERE version = 1;
DELETE FROM plans WHERE code IN ('free','starter','growth','enterprise');
"""
