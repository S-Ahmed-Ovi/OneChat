/* OneChat landing page and integration guide: language switch, live plans, optional live demo, copy buttons, tabs.
   Plain script, no dependencies. Text lives in the I18N table; elements carry data-i18n="key". */
(function () {
  "use strict";

  var I18N = {
    en: {
      nav_how: "How it works", nav_features: "Features", nav_integrate: "Integrate", nav_pricing: "Pricing", nav_faq: "FAQ", nav_guide: "Guide",
      sign_in: "Sign in", create: "Create a workspace", menu: "Menu",
      hero_title: "Answers for your customers, <span class=\"soft\">straight from your own documents.</span>",
      hero_lead: "OneChat reads your price lists, policies and help pages, then answers questions on your website in English, Bangla and Banglish. Every answer shows its source. When the answer isn't in your documents, it says so instead of guessing.",
      hero_guide: "Read the integration guide",
      hero_fine: "Free plan available. Every new workspace is reviewed before it goes live.",
      demo_live: "Try the live demo",
      convo_name: "Acme Cloud Assistant", convo_sub: "Usually answers in seconds",
      convo_q1: "refund kotodin lage?",
      convo_a1: "অনুমোদিত রিফান্ড ১০ কার্যদিবসের মধ্যে আপনার মূল পেমেন্ট পদ্ধতিতে ফেরত দেওয়া হয়। বিকাশ ও নগদের রিফান্ড একই ওয়ালেট নম্বরে যায়।",
      convo_q2: "And for a yearly plan?",
      convo_a2: "Yearly plans can be refunded within 30 days of the first payment. Renewals are not refundable.",
      convo_src: "Billing and refunds › Refund policy",
      tr_lang: "Banglish → Bangla", tr_cache: "cache: new question", tr_found: "3 passages", tr_conf: "confident", tr_calls: "AI calls: 1",
      convo_cap: "An example conversation with the fictional Acme Cloud demo data.",
      how_title: "How a question is answered",
      how_lead: "Each question takes the cheapest path that can answer it correctly. Most never need more than one AI call, and many need none.",
      how1_t: "Check the memory", how1_p: "The same question, or one with the same meaning, answered before? The saved answer comes back instantly.",
      how2_t: "Search your knowledge", how2_p: "OneChat looks for the right paragraphs by meaning and by exact words at the same time, in your own documents only.",
      how3_t: "Check the evidence", how3_p: "If nothing found is strong enough, the assistant says it doesn't know, politely, in the customer's language. No AI call is made.",
      how4_t: "Write one answer", how4_p: "One AI call writes the reply from the found paragraphs, with numbered sources. Numbers are checked against your text.",
      calls: "AI calls",
      how_note: "<b>No extra AI calls.</b> Understanding the question, translating Banglish and rewriting follow-ups are done by OneChat's own rules, not by asking an AI. That keeps answers fast and costs predictable.",
      feat_title: "Built to be right, fast and private",
      feat_lead: "Everything a support assistant needs, without the parts that make chatbots slow, expensive or unreliable.",
      f1_t: "Understands meaning, not just words", f1_p: "Your documents are turned into embeddings: number patterns that capture meaning. \"How do I get my money back?\" finds your refund policy even though the words differ.",
      f2_t: "One AI call at most", f2_p: "No hidden chains of AI calls. Questions the documents can't answer are stopped before any AI cost.",
      f3_t: "A cache that knows when not to answer", f3_p: "Repeated and similar questions are answered instantly from memory. Codes, numbers and negative words must match, so \"plan PRO-12\" never gets the answer for \"PRO-24\".",
      f4_t: "Only your facts, with sources", f4_p: "Answers come from your documents and show where they came from. Prices, dates and amounts are copied exactly, never estimated.",
      f5_t: "English, Bangla and Banglish", f5_p: "Customers can write the way they talk, including mixed sentences, and get replies in their language. More languages are coming.",
      f6_t: "Your data stays yours", f6_p: "Each business's data is kept apart by the database itself. Keys are encrypted. Enterprise plans can keep search fully on your own server.",
      f7_t: "Reads what you already have", f7_p: "PDF, Word, Excel, PowerPoint, scanned pages and photos (OCR), or your website. Headings and tables keep their structure.",
      f8_t: "Learns where it falls short", f8_p: "See what customers ask, how fast answers are and which questions went unanswered. Turn any of them into an FAQ in one click.",
      integ_title: "On your website in minutes",
      integ_lead: "One line of code. Works with any website: plain HTML, WordPress, Shopify, React, Next.js and more.",
      s1_t: "Create a workspace", s1_p: "Sign up and add your business name. We review it, usually the same day.",
      s2_t: "Add your knowledge", s2_p: "Upload files, add your website or write FAQs. Test answers in the Playground.",
      s3_t: "Paste one line", s3_p: "Allow your website's address, copy the code, and paste it before </body>.",
      integ_more: "Full integration guide",
      copy: "Copy", copied: "Copied",
      price_title: "Simple plans", price_lead: "Start free. Upgrade when your customers ask more.",
      per_month: "/ month", free: "Free", custom_price: "Let's talk",
      p_answers: "answers a month", p_docs: "documents", p_storage: "storage", p_sites: "websites", p_site: "website", p_chats: "chats at the same time",
      p_private: "Private processing", choose: "Choose", contact_us: "Contact us",
      plans_note: "Prices in Bangladeshi taka. Billing is handled directly with you for now.",
      plans_error: "Plans could not be loaded. Create a workspace to see them.",
      faq_title: "Questions",
      q1: "What does a customer see when the answer isn't in my documents?", a1: "A polite reply in their language saying the assistant doesn't have that information. You can add your phone number, email or a page link to that reply.",
      q2: "Which AI model do you use?", a2: "OneChat works with leading AI providers and chooses models per plan. You don't need an AI account of your own, and usage is included in your plan.",
      q3: "Can it answer in languages other than English and Bangla?", a3: "English, Bangla and Banglish are fully supported today. More languages are on the way.",
      q4: "Will the chat slow down my website?", a4: "No. Only a small button loads with your page (about 11 KB). The chat window loads when someone opens it.",
      q5: "Can I change how it talks?", a5: "Yes. Choose tone, answer length, Bangla form of address (আপনি or তুমি), emoji and topics to avoid, and add up to 300 words about your business, customers and what to recommend. Colours, name, logo and greeting are yours to set too.",
      q6: "Where is my data kept?", a6: "On OneChat's servers, separated from every other business. You can export everything or ask for it to be deleted at any time.",
      closing: "Give your customers answers at any hour.",
      foot_made: "OneChat. Support answers from your own knowledge.",
    },
    bn: {
      nav_how: "যেভাবে কাজ করে", nav_features: "সুবিধা", nav_integrate: "যুক্ত করুন", nav_pricing: "মূল্য", nav_faq: "প্রশ্নোত্তর", nav_guide: "গাইড",
      sign_in: "সাইন ইন", create: "ওয়ার্কস্পেস তৈরি করুন", menu: "মেনু",
      hero_title: "আপনার গ্রাহকদের উত্তর, <span class=\"soft\">সরাসরি আপনার নিজের তথ্য থেকে।</span>",
      hero_lead: "OneChat আপনার মূল্যতালিকা, নীতিমালা আর সাহায্য পাতা পড়ে নেয়, তারপর আপনার ওয়েবসাইটে ইংরেজি, বাংলা ও বাংলিশে গ্রাহকদের প্রশ্নের উত্তর দেয়। প্রতিটি উত্তরের সাথে সূত্র দেখায়। আপনার তথ্যে উত্তর না থাকলে আন্দাজ না করে সেটাই জানিয়ে দেয়।",
      hero_guide: "ইন্টিগ্রেশন গাইড পড়ুন",
      hero_fine: "ফ্রি প্ল্যান আছে। প্রতিটি নতুন ওয়ার্কস্পেস চালু হওয়ার আগে যাচাই করা হয়।",
      demo_live: "লাইভ ডেমো চালান",
      convo_name: "Acme Cloud সহকারী", convo_sub: "সাধারণত কয়েক সেকেন্ডে উত্তর দেয়",
      convo_q1: "refund kotodin lage?",
      convo_a1: "অনুমোদিত রিফান্ড ১০ কার্যদিবসের মধ্যে আপনার মূল পেমেন্ট পদ্ধতিতে ফেরত দেওয়া হয়। বিকাশ ও নগদের রিফান্ড একই ওয়ালেট নম্বরে যায়।",
      convo_q2: "বাৎসরিক প্ল্যানের ক্ষেত্রে?",
      convo_a2: "বাৎসরিক প্ল্যানে প্রথম পেমেন্টের ৩০ দিনের মধ্যে রিফান্ড পাওয়া যায়। নবায়নের টাকা ফেরতযোগ্য নয়।",
      convo_src: "বিলিং ও রিফান্ড › রিফান্ড নীতি",
      tr_lang: "বাংলিশ → বাংলা", tr_cache: "ক্যাশ: নতুন প্রশ্ন", tr_found: "৩টি অংশ পাওয়া গেছে", tr_conf: "নিশ্চিত", tr_calls: "AI কল: ১",
      convo_cap: "কাল্পনিক Acme Cloud ডেমো তথ্য দিয়ে একটি উদাহরণ কথোপকথন।",
      how_title: "একটি প্রশ্নের উত্তর যেভাবে তৈরি হয়",
      how_lead: "প্রতিটি প্রশ্ন সবচেয়ে কম খরচের পথে যায়, যে পথে সঠিক উত্তর দেওয়া যায়। বেশিরভাগ প্রশ্নে একটির বেশি AI কল লাগে না, অনেক প্রশ্নে একটিও না।",
      how1_t: "আগের উত্তর খোঁজা", how1_p: "একই প্রশ্ন বা একই অর্থের প্রশ্নের উত্তর আগে দেওয়া হয়েছে? তাহলে সংরক্ষিত উত্তর সাথে সাথে চলে আসে।",
      how2_t: "আপনার তথ্যে খোঁজা", how2_p: "OneChat অর্থ ও হুবহু শব্দ, দুইভাবেই একসাথে সঠিক অনুচ্ছেদ খোঁজে, শুধু আপনার নিজের নথিতে।",
      how3_t: "প্রমাণ যাচাই", how3_p: "যা পাওয়া গেল তা যথেষ্ট জোরালো না হলে সহকারী ভদ্রভাবে, গ্রাহকের ভাষায় জানায় যে সে জানে না। কোনো AI কল হয় না।",
      how4_t: "একটি উত্তর লেখা", how4_p: "একটি AI কল পাওয়া অনুচ্ছেদ থেকে নম্বরসহ সূত্র দিয়ে উত্তর লেখে। সংখ্যাগুলো আপনার লেখার সাথে মিলিয়ে দেখা হয়।",
      calls: "AI কল",
      how_note: "<b>বাড়তি কোনো AI কল নেই।</b> প্রশ্ন বোঝা, বাংলিশ অনুবাদ আর পরের প্রশ্ন বোঝা হয় OneChat-এর নিজস্ব নিয়মে, AI-কে জিজ্ঞেস করে নয়। তাই উত্তর দ্রুত আসে আর খরচ থাকে আগে থেকে জানা।",
      feat_title: "সঠিক, দ্রুত আর নিরাপদ হওয়ার জন্য তৈরি",
      feat_lead: "একটি সাপোর্ট সহকারীর যা যা দরকার সবই আছে, শুধু সেই অংশগুলো নেই যেগুলো চ্যাটবটকে ধীর, ব্যয়বহুল বা অনির্ভরযোগ্য করে।",
      f1_t: "শব্দ নয়, অর্থ বোঝে", f1_p: "আপনার নথিগুলো এমবেডিংয়ে রূপান্তর করা হয়: সংখ্যার এমন বিন্যাস যা অর্থ ধরে রাখে। \"টাকা কীভাবে ফেরত পাব?\" লিখলেও শব্দ আলাদা হওয়া সত্ত্বেও আপনার রিফান্ড নীতি খুঁজে পায়।",
      f2_t: "সর্বোচ্চ একটি AI কল", f2_p: "লুকানো একের পর এক AI কল নেই। যে প্রশ্নের উত্তর নথিতে নেই, সেটা AI খরচের আগেই থামিয়ে দেওয়া হয়।",
      f3_t: "যে ক্যাশ জানে কখন উত্তর দেবে না", f3_p: "বারবার আসা ও কাছাকাছি প্রশ্নের উত্তর সাথে সাথে স্মৃতি থেকে আসে। কোড, সংখ্যা ও না-বোধক শব্দ মিলতে হয়, তাই \"PRO-12 প্ল্যান\" কখনো \"PRO-24\"-এর উত্তর পায় না।",
      f4_t: "শুধু আপনার তথ্য, সূত্রসহ", f4_p: "উত্তর আসে আপনার নথি থেকে এবং কোথা থেকে এসেছে তা দেখায়। দাম, তারিখ ও পরিমাণ হুবহু নেওয়া হয়, কখনো আন্দাজ করা হয় না।",
      f5_t: "ইংরেজি, বাংলা ও বাংলিশ", f5_p: "গ্রাহকেরা যেভাবে কথা বলেন সেভাবেই লিখতে পারেন, মেশানো বাক্যেও, আর উত্তর পান নিজের ভাষায়। আরও ভাষা আসছে।",
      f6_t: "আপনার তথ্য আপনারই থাকে", f6_p: "প্রতিটি ব্যবসার তথ্য ডেটাবেস নিজেই আলাদা রাখে। কী-গুলো এনক্রিপ্ট করা থাকে। এন্টারপ্রাইজ প্ল্যানে খোঁজার পুরো কাজ আপনার নিজের সার্ভারেই রাখা যায়।",
      f7_t: "যা আছে তা-ই পড়ে নেয়", f7_p: "PDF, Word, Excel, PowerPoint, স্ক্যান করা পাতা ও ছবি (OCR), অথবা আপনার ওয়েবসাইট। শিরোনাম ও টেবিলের কাঠামো ঠিক থাকে।",
      f8_t: "কোথায় ঘাটতি তা জানায়", f8_p: "গ্রাহকেরা কী জিজ্ঞেস করছেন, উত্তর কত দ্রুত আসছে আর কোন প্রশ্নের উত্তর মেলেনি দেখুন। যেকোনোটিকে এক ক্লিকে FAQ বানান।",
      integ_title: "কয়েক মিনিটেই আপনার ওয়েবসাইটে",
      integ_lead: "এক লাইনের কোড। যেকোনো ওয়েবসাইটে চলে: সাধারণ HTML, WordPress, Shopify, React, Next.js সহ আরও অনেক।",
      s1_t: "ওয়ার্কস্পেস তৈরি করুন", s1_p: "সাইন আপ করে ব্যবসার নাম দিন। আমরা যাচাই করি, সাধারণত একই দিনে।",
      s2_t: "আপনার তথ্য যোগ করুন", s2_p: "ফাইল আপলোড করুন, ওয়েবসাইট যোগ করুন বা FAQ লিখুন। Playground-এ উত্তর পরীক্ষা করুন।",
      s3_t: "এক লাইন পেস্ট করুন", s3_p: "আপনার ওয়েবসাইটের ঠিকানা অনুমতি দিন, কোড কপি করে </body>-এর আগে পেস্ট করুন।",
      integ_more: "পূর্ণ ইন্টিগ্রেশন গাইড (ইংরেজিতে)",
      copy: "কপি", copied: "কপি হয়েছে",
      price_title: "সহজ প্ল্যান", price_lead: "ফ্রি দিয়ে শুরু করুন। গ্রাহকের প্রশ্ন বাড়লে আপগ্রেড করুন।",
      per_month: "/ মাস", free: "ফ্রি", custom_price: "আলোচনা সাপেক্ষে",
      p_answers: "উত্তর প্রতি মাসে", p_docs: "নথি", p_storage: "স্টোরেজ", p_sites: "ওয়েবসাইট", p_site: "ওয়েবসাইট", p_chats: "একসাথে চ্যাট",
      p_private: "প্রাইভেট প্রসেসিং", choose: "বেছে নিন", contact_us: "যোগাযোগ করুন",
      plans_note: "মূল্য বাংলাদেশি টাকায়। আপাতত বিলিং সরাসরি আপনার সাথে করা হয়।",
      plans_error: "প্ল্যান লোড করা যায়নি। দেখতে একটি ওয়ার্কস্পেস তৈরি করুন।",
      faq_title: "প্রশ্নোত্তর",
      q1: "আমার নথিতে উত্তর না থাকলে গ্রাহক কী দেখবেন?", a1: "তাঁর ভাষায় একটি ভদ্র উত্তর, যেখানে বলা থাকে সহকারীর কাছে এই তথ্য নেই। চাইলে সেই উত্তরে আপনার ফোন নম্বর, ইমেইল বা কোনো পাতার লিংক যোগ করতে পারেন।",
      q2: "আপনারা কোন AI মডেল ব্যবহার করেন?", a2: "OneChat শীর্ষস্থানীয় AI প্রোভাইডারদের সাথে কাজ করে এবং প্ল্যান অনুযায়ী মডেল বেছে নেয়। আপনার নিজের AI অ্যাকাউন্ট লাগবে না, ব্যবহার প্ল্যানের মধ্যেই ধরা আছে।",
      q3: "ইংরেজি ও বাংলা ছাড়া অন্য ভাষায় উত্তর দিতে পারে?", a3: "এখন ইংরেজি, বাংলা ও বাংলিশ পুরোপুরি সমর্থিত। আরও ভাষা আসছে।",
      q4: "চ্যাট কি আমার ওয়েবসাইট ধীর করবে?", a4: "না। পাতার সাথে শুধু একটি ছোট বাটন লোড হয় (প্রায় ১১ KB)। কেউ চ্যাট খুললে তবেই চ্যাট উইন্ডো লোড হয়।",
      q5: "সহকারী কীভাবে কথা বলবে তা বদলানো যায়?", a5: "হ্যাঁ। ভঙ্গি, উত্তরের দৈর্ঘ্য, বাংলায় সম্বোধন (আপনি বা তুমি), ইমোজি আর এড়িয়ে চলার বিষয় বেছে নিন, আর আপনার ব্যবসা, গ্রাহক ও কী সুপারিশ করতে হবে তা নিয়ে ৩০০ শব্দ পর্যন্ত লিখুন। রং, নাম, লোগো ও শুভেচ্ছাবার্তাও আপনি ঠিক করবেন।",
      q6: "আমার তথ্য কোথায় থাকে?", a6: "OneChat-এর সার্ভারে, অন্য সব ব্যবসা থেকে আলাদা করে। যেকোনো সময় সব তথ্য এক্সপোর্ট করতে বা মুছে ফেলতে বলতে পারেন।",
      closing: "যেকোনো সময় আপনার গ্রাহকদের উত্তর দিন।",
      foot_made: "OneChat. আপনার নিজের তথ্য থেকে সাপোর্ট উত্তর।",
    },
  };

  var store = {
    get: function (k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } },
  };
  var fixed = document.body.getAttribute("data-lang-fixed");   // the integration guide is written in English only
  var lang = fixed || store.get("oc:site-lang") || ((navigator.language || "").toLowerCase().indexOf("bn") === 0 ? "bn" : "en");
  var plansCache = null;

  function t(key) { return (I18N[lang] && I18N[lang][key]) || I18N.en[key] || ""; }
  var DIGITS = "০১২৩৪৫৬৭৮৯";
  function num(n) {
    var s = Number(n).toLocaleString("en-US");
    return lang === "bn" ? s.replace(/[0-9]/g, function (d) { return DIGITS[+d]; }) : s;
  }

  function apply() {
    document.documentElement.lang = lang;
    document.querySelectorAll("[data-i18n]").forEach(function (el) { el.textContent = t(el.getAttribute("data-i18n")); });
    // Only our own, fixed strings (with <b>/<span>) use HTML; nothing from users or the network goes through here.
    // security: fixed-strings
    document.querySelectorAll("[data-i18n-html]").forEach(function (el) { el.innerHTML = t(el.getAttribute("data-i18n-html")); });
    document.querySelectorAll("[data-i18n-label]").forEach(function (el) { el.setAttribute("aria-label", t(el.getAttribute("data-i18n-label"))); });
    document.querySelectorAll(".lang button").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-lang") === lang)); });
    if (plansCache) renderPlans(plansCache);
    if (window.OneChat && window.OneChat.setLanguage) window.OneChat.setLanguage(lang);
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function fmtStorage(bytes) {
    // Binary units, as in the console: 5120 MB of quota shows as "5 GB".
    var gb = bytes / 1073741824;
    return gb >= 1 ? num(Math.round(gb * 10) / 10) + " GB" : num(Math.round(bytes / 1048576)) + " MB";
  }

  function renderPlans(plans) {
    var box = document.getElementById("plans");
    if (!box) return;
    box.textContent = "";
    plans.forEach(function (p) {
      var card = el("div", "plan" + (p.code === "growth" ? " featured" : ""));
      card.appendChild(el("h3", "", p.name));
      var price = el("div", "price");
      if (p.price_minor === 0) price.textContent = t("free");
      else if (p.price_minor == null) price.textContent = t("custom_price");
      else {
        price.textContent = "৳" + num(Math.round(p.price_minor / 100)) + " ";
        price.appendChild(el("small", "", t("per_month")));
      }
      card.appendChild(price);
      var ul = el("ul");
      [[p.monthly_messages, "p_answers"], [p.max_documents, "p_docs"], [null, "p_storage", fmtStorage(p.max_storage_bytes)],
        [p.max_web_sources, p.max_web_sources === 1 ? "p_site" : "p_sites"], [p.max_concurrent_chats, "p_chats"]].forEach(function (row) {
        var li = el("li");
        li.appendChild(el("b", "", row[2] || num(row[0])));
        li.appendChild(document.createTextNode(" " + t(row[1])));
        ul.appendChild(li);
      });
      if (p.allows_private_processing) ul.appendChild(el("li", "", t("p_private")));
      card.appendChild(ul);
      var selfServe = ["free", "starter", "growth"].indexOf(p.code) !== -1;
      var a = el("a", "btn " + (p.code === "growth" ? "primary" : "quiet"), selfServe ? t("choose") : t("contact_us"));
      a.href = selfServe ? "/app/#/signup?plan=" + encodeURIComponent(p.code) : "/app/#/signup";
      card.appendChild(a);
      box.appendChild(card);
    });
  }

  function loadPlans() {
    var box = document.getElementById("plans");
    if (!box) return;
    fetch("/v1/public/plans").then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
      .then(function (plans) { plansCache = plans; renderPlans(plans); })
      .catch(function () { box.textContent = ""; box.appendChild(el("p", "plans-note", t("plans_error"))); });
  }

  function loadDemo() {
    var btn = document.getElementById("live-demo");
    if (!btn) return;
    fetch("/v1/public/site").then(function (r) { return r.ok ? r.json() : {}; }).then(function (s) {
      if (!s.demo_widget_key) return;
      var sc = document.createElement("script");
      sc.src = "/widget/onechat.js";
      sc.defer = true;
      sc.setAttribute("data-key", s.demo_widget_key);
      sc.setAttribute("data-lang", lang);
      document.body.appendChild(sc);
      btn.hidden = false;
      btn.addEventListener("click", function () { if (window.OneChat) window.OneChat.open(); });
    }).catch(function () { /* no demo */ });
  }

  function copyButtons() {
    document.querySelectorAll("[data-copy]").forEach(function (b) {
      b.addEventListener("click", function () {
        var src = document.getElementById(b.getAttribute("data-copy"));
        var text = src ? src.innerText : "";
        var done = function () { b.textContent = t("copied"); setTimeout(function () { b.textContent = t("copy"); }, 1600); };
        if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, function () { /* blocked */ });
      });
    });
    // Show the real address of this OneChat in code samples.
    document.querySelectorAll(".host").forEach(function (s) { s.textContent = location.origin; });
  }

  function tabs() {
    document.querySelectorAll(".tabs").forEach(function (box) {
      var list = box.querySelectorAll("[role=tab]");
      list.forEach(function (tab, i) {
        tab.addEventListener("click", function () { select(i); });
        tab.addEventListener("keydown", function (e) {
          if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
            var n = (i + (e.key === "ArrowRight" ? 1 : list.length - 1)) % list.length;
            select(n); list[n].focus();
          }
        });
      });
      function select(n) {
        list.forEach(function (tab, i) {
          tab.setAttribute("aria-selected", String(i === n));
          tab.tabIndex = i === n ? 0 : -1;
          document.getElementById(tab.getAttribute("aria-controls")).hidden = i !== n;
        });
      }
    });
  }

  function menu() {
    var b = document.querySelector(".menu-btn"), nav = document.querySelector(".top nav");
    if (!b || !nav) return;
    b.addEventListener("click", function () {
      var open = nav.classList.toggle("open");
      b.setAttribute("aria-expanded", String(open));
    });
    nav.addEventListener("click", function (e) { if (e.target.tagName === "A") { nav.classList.remove("open"); b.setAttribute("aria-expanded", "false"); } });
  }

  document.querySelectorAll(".lang button").forEach(function (b) {
    b.addEventListener("click", function () { lang = b.getAttribute("data-lang"); store.set("oc:site-lang", lang); apply(); });
  });
  var year = document.getElementById("year");
  if (year) year.textContent = String(new Date().getFullYear());
  apply();
  menu();
  copyButtons();
  tabs();
  loadPlans();
  loadDemo();
})();
