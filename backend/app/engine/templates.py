"""Every fixed reply, in the customer's language. No model words them, so none can say too much."""

from app.engine.reading import Language

B, L, E = Language.BANGLA, Language.BANGLISH, Language.ENGLISH

_TEXTS: dict[str, dict[Language, str]] = {
    "RECEIVED": {
        E: "We have your report and are checking the bank's records right now. Please don't share any code or PIN with "
        "anyone, even if they say they are from the bank. If we ask you something, please answer quickly.",
        L: "Apnar obhijog amra peyechi, ekhoni bank er record dekhchi. Karo sathe kono code ba PIN share korben na, "
        "bank er lok bolleo na. Amra kichu jante chaile taratari janaben.",
        B: "আপনার অভিযোগ আমরা পেয়েছি, এখনই ব্যাংকের রেকর্ড দেখছি। কারও সঙ্গে কোনো কোড বা PIN শেয়ার করবেন না, "
        "ব্যাংকের লোক বললেও না। আমরা কিছু জানতে চাইলে দ্রুত জানাবেন।",
    },
    "RELATIVE": {
        E: "Thank you, we have received the report. To protect privacy, we can discuss an account only with its owner. "
        "Please ask them to write to their bank from their own login, to share no code or PIN, and to file a police "
        "report (GD).",
        L: "Dhonnobad, report ta amra peyechi. Privacy er karone account er malik chara karo sathe account niye kotha "
        "bola jay na. Unake nijer login theke bank e likhte bolun, kono code ba PIN na dite bolun, ar thanay GD korte "
        "bolun.",
        B: "ধন্যবাদ, অভিযোগটি আমরা পেয়েছি। গোপনীয়তার জন্য অ্যাকাউন্টের মালিক ছাড়া কারও সঙ্গে অ্যাকাউন্ট নিয়ে কথা বলা যায় না। "
        "তাঁকে নিজের লগইন থেকে ব্যাংকে লিখতে, কোনো কোড বা PIN না দিতে এবং থানায় GD করতে বলুন।",
    },
    "RECOVERED": {
        E: "We followed your money and all of it, {frozen}, is now frozen. Nobody can take it out. Your bank will contact "
        "you about getting it back. Please file a police report (GD) and never share a code or PIN.",
        L: "Apnar taka amra khuje peyechi. Puro {frozen} ekhon freeze kora ache, keu tulte parbe na. Taka ferot er "
        "byapare bank apnar sathe jogajog korbe. Thanay GD korun, ar kokhono code ba PIN share korben na.",
        B: "আপনার টাকা আমরা খুঁজে পেয়েছি। পুরো {frozen} এখন ফ্রিজ করা আছে, কেউ তুলতে পারবে না। টাকা ফেরতের ব্যাপারে ব্যাংক "
        "আপনার সঙ্গে যোগাযোগ করবে। থানায় GD করুন, আর কখনো কোড বা PIN শেয়ার করবেন না।",
    },
    "PARTIAL": {
        E: "We froze {frozen} of the {stolen} that was taken. The rest left before it could be stopped. Your bank will "
        "contact you about the frozen part. Please file a police report (GD) and never share a code or PIN.",
        L: "{stolen} er moddhe {frozen} amra freeze korte perechi. Baki taka age-i chole giyechilo. Freeze kora taka niye "
        "bank apnar sathe jogajog korbe. Thanay GD korun, ar kokhono code ba PIN share korben na.",
        B: "{stolen}-এর মধ্যে {frozen} আমরা ফ্রিজ করতে পেরেছি। বাকি টাকা আগেই চলে গিয়েছিল। ফ্রিজ করা টাকা নিয়ে ব্যাংক আপনার "
        "সঙ্গে যোগাযোগ করবে। থানায় GD করুন, আর কখনো কোড বা PIN শেয়ার করবেন না।",
    },
    "LOST": {
        E: "We are sorry. We followed your {stolen}, but it was gone before it could be frozen. Please file a police "
        "report (GD) and give your bank a copy. Never share a code or PIN with anyone.",
        L: "Amra dukkhito. Apnar {stolen} kothay geche amra dekhechi, kintu freeze korar agei taka chole geche. Thanay GD "
        "korun ar copy bank e din. Kono code ba PIN karo sathe share korben na.",
        B: "আমরা দুঃখিত। আপনার {stolen} কোথায় গেছে আমরা দেখেছি, কিন্তু ফ্রিজ করার আগেই টাকা চলে গেছে। থানায় GD করুন এবং কপি "
        "ব্যাংকে দিন। কোনো কোড বা PIN কারও সঙ্গে শেয়ার করবেন না।",
    },
    "SPENT": {
        E: "We followed your {stolen}. It was used to pay a working business, and the rules protect an honest seller's "
        "income, so we can't freeze it. Please file a police report (GD) and ask your bank's complaint desk for help.",
        L: "Apnar {stolen} amra khuje dekhechi. Taka ta ekta cholti byabshay kena-kata te khoroch hoyeche. Shot "
        "bikretar ay freeze kora niyome nei. Thanay GD korun ar bank er complaint desk er shahajjo nin.",
        B: "আপনার {stolen} আমরা খুঁজে দেখেছি। টাকাটি একটি চলমান ব্যবসায় কেনাকাটায় খরচ হয়েছে। সৎ বিক্রেতার আয় ফ্রিজ করার নিয়ম নেই। "
        "থানায় GD করুন এবং ব্যাংকের অভিযোগ ডেস্কের সাহায্য নিন।",
    },
    "REJECTED_PAID_BEFORE": {
        E: "We checked your report against the bank's records. Your own account shows at least {count} earlier payments "
        "to the same account, so the records don't show a theft and we did not freeze anyone's money. If this is about "
        "goods or a service, please speak to the seller or use the bank's complaint desk. If you have new proof, write "
        "to us again.",
        L: "Apnar obhijog amra bank er record er sathe miliyechi. Apnar account theke ek-i account e age-o ontoto "
        "{count} bar taka geche, tai record e churir proman nei ar karo taka freeze kora hoyni. Kena-kata niye shomossha "
        "hole bikretar sathe ba bank er complaint desk e kotha bolun. Notun proman thakle abar likhun.",
        B: "আপনার অভিযোগ আমরা ব্যাংকের রেকর্ডের সঙ্গে মিলিয়েছি। আপনার অ্যাকাউন্ট থেকে একই অ্যাকাউন্টে আগেও অন্তত {count} বার টাকা "
        "গেছে, তাই রেকর্ডে চুরির প্রমাণ নেই এবং কারও টাকা ফ্রিজ করা হয়নি। কেনাকাটা নিয়ে সমস্যা হলে বিক্রেতা বা ব্যাংকের অভিযোগ ডেস্কে "
        "কথা বলুন। নতুন প্রমাণ থাকলে আবার লিখুন।",
    },
    "REJECTED": {
        E: "We checked your report against the bank's records, and they don't show a theft, so we did not freeze "
        "anyone's money. If this is about goods or a service, please speak to the seller or use the bank's complaint "
        "desk. If you have new proof, write to us again.",
        L: "Apnar obhijog amra bank er record er sathe miliyechi. Record e churir proman nei, tai karo taka freeze kora "
        "hoyni. Kena-kata niye shomossha hole bikretar sathe ba bank er complaint desk e kotha bolun. Notun proman thakle "
        "abar likhun.",
        B: "আপনার অভিযোগ আমরা ব্যাংকের রেকর্ডের সঙ্গে মিলিয়েছি। রেকর্ডে চুরির প্রমাণ নেই, তাই কারও টাকা ফ্রিজ করা হয়নি। "
        "কেনাকাটা নিয়ে সমস্যা হলে বিক্রেতা বা ব্যাংকের অভিযোগ ডেস্কে কথা বলুন। নতুন প্রমাণ থাকলে আবার লিখুন।",
    },
    "REJECTED_GIVEN_BACK": {
        E: "We checked your report against the bank's records. At first we froze the money, but your answers and the "
        "records don't show a theft, so we had to release it. If this is about goods or a service, please speak to the "
        "seller or use the bank's complaint desk. If you have new proof, write to us again.",
        L: "Apnar obhijog amra bank er record er sathe miliyechi. Prothome taka freeze kora hoyechilo, kintu apnar uttor "
        "ar record e churir proman nei, tai taka chere dite hoyeche. Kena-kata niye shomossha hole bikretar sathe ba "
        "bank er complaint desk e kotha bolun. Notun proman thakle abar likhun.",
        B: "আপনার অভিযোগ আমরা ব্যাংকের রেকর্ডের সঙ্গে মিলিয়েছি। প্রথমে টাকা ফ্রিজ করা হয়েছিল, কিন্তু আপনার উত্তর ও রেকর্ডে "
        "চুরির প্রমাণ নেই, তাই টাকা ছেড়ে দিতে হয়েছে। কেনাকাটা নিয়ে সমস্যা হলে বিক্রেতা বা ব্যাংকের অভিযোগ ডেস্কে কথা বলুন। "
        "নতুন প্রমাণ থাকলে আবার লিখুন।",
    },
    "NOT_FOUND": {
        E: "We looked through your accounts and couldn't find the payment you describe. Please check the amount, the time "
        "or the transaction id, and write to us again. Don't share any code or PIN.",
        L: "Apnar account gulo dekhechi, kintu je payment er kotha bolechen seta pai nai. Poriman, shomoy ba transaction "
        "id ta dekhe abar likhun. Kono code ba PIN share korben na.",
        B: "আপনার অ্যাকাউন্টগুলো দেখেছি, কিন্তু যে লেনদেনের কথা বলেছেন সেটি পাইনি। পরিমাণ, সময় বা ট্রানজ্যাকশন আইডি দেখে আবার "
        "লিখুন। কোনো কোড বা PIN শেয়ার করবেন না।",
    },
    "RELEASED": {
        E: "We checked where the money came from, and it fits your account's records. Your {amount} is free to use again. "
        "We are sorry for the trouble.",
        L: "Taka kotha theke esheche amra dekhechi, apnar account er record er sathe mile geche. Apnar {amount} ekhon "
        "abar use korte parben. Kosto deyar jonno dukkhito.",
        B: "টাকা কোথা থেকে এসেছে আমরা দেখেছি, আপনার অ্যাকাউন্টের রেকর্ডের সঙ্গে মিলেছে। আপনার {amount} এখন আবার ব্যবহার করতে "
        "পারবেন। কষ্ট দেওয়ার জন্য দুঃখিত।",
    },
    "RELEASE_REFUSED": {
        E: "We can't release the {amount} yet. What you told us about the money doesn't match the account's records. "
        "Owning the account isn't enough. If you can show who sent the money and why, please take it to your branch.",
        L: "{amount} ekhon chara jacche na. Taka ta niye ja bolechen, account er record er sathe mile na. Shudhu account "
        "er malik hole hobe na. Ke keno taka pathiyeche tar proman thakle branch e niye ashun.",
        B: "{amount} এখন ছাড়া যাচ্ছে না। টাকাটি নিয়ে যা বলেছেন, অ্যাকাউন্টের রেকর্ডের সঙ্গে মেলে না। শুধু অ্যাকাউন্টের মালিক হওয়াই "
        "যথেষ্ট নয়। কে কেন টাকা পাঠিয়েছে তার প্রমাণ থাকলে শাখায় নিয়ে আসুন।",
    },
    "NO_FREEZE": {
        E: "We looked at your accounts and found no frozen money. If a payment still isn't going through, please tell us "
        "the amount and the time.",
        L: "Apnar account gulo dekhechi, kono taka freeze kora nei. Tobuo payment na gele poriman ar shomoy ta janan.",
        B: "আপনার অ্যাকাউন্টগুলো দেখেছি, কোনো টাকা ফ্রিজ করা নেই। তবুও লেনদেন না হলে পরিমাণ আর সময় জানান।",
    },
    "PRIVATE": {
        E: "For privacy, we can't share anything about another person's account, whoever is asking. We have noted your "
        "concern. Please ask the owner to write from their own login. They can also change their PIN right away.",
        L: "Privacy er karone onno karo account er kono tottho dewa jay na, je-i jiggesh korun. Apnar chinta amra note "
        "korechi. Account er malik ke nijer login theke likhte bolun. Uni ekhoni PIN bodle nite paren.",
        B: "গোপনীয়তার জন্য অন্য কারও অ্যাকাউন্টের কোনো তথ্য দেওয়া যায় না, যিনিই জিজ্ঞেস করুন। আপনার উদ্বেগ আমরা লিখে রেখেছি। "
        "অ্যাকাউন্টের মালিককে নিজের লগইন থেকে লিখতে বলুন। তিনি এখনই PIN বদলে নিতে পারেন।",
    },
    "SHARED": {
        E: "Thank you. The code and your answers are right, so we can tell you about this account. Balance: {balance}. "
        "Latest payments: {payments}. If you don't recognise one of them, write to us at once. Never share a code or PIN.",
        L: "Dhonnobad. Code ar apnar uttor thik ache, tai ei account er kotha janate parchi. Balance: {balance}. Shesh "
        "payment gulo: {payments}. Kono ekta chinte na parle shathe shathe janan. Kono code ba PIN share korben na.",
        B: "ধন্যবাদ। কোড আর আপনার উত্তর ঠিক আছে, তাই এই অ্যাকাউন্ট সম্পর্কে জানাতে পারছি। ব্যালেন্স: {balance}। সর্বশেষ "
        "লেনদেন: {payments}। কোনোটি চিনতে না পারলে সঙ্গে সঙ্গে জানান। কোনো কোড বা PIN শেয়ার করবেন না।",
    },
    "ALREADY_OPEN": {
        E: "We already have a case about this and your message has been added to it. You don't need to report it again.",
        L: "Ei bishoye amader ekta case cholche, apnar message ta setay jog kora hoyeche. Abar report korte hobe na.",
        B: "এই বিষয়ে আমাদের একটি কেস চলছে, আপনার বার্তাটি তাতে যোগ করা হয়েছে। আবার অভিযোগ করতে হবে না।",
    },
    "CANT_ANSWER": {
        E: "We couldn't find this in your bank's documents, and we don't want to guess. Please ask your branch or call the "
        "bank's helpline.",
        L: "Apnar bank er document e eta pai nai, ar andaj e kichu bolte chai na. Branch e ba bank er helpline e jiggesh "
        "korun.",
        B: "আপনার ব্যাংকের নথিতে এটি পাইনি, আর আন্দাজে কিছু বলতে চাই না। শাখায় বা ব্যাংকের হেল্পলাইনে জিজ্ঞেস করুন।",
    },
    "SENT_TO_BRANCH": {
        E: "We have your message, but we couldn't check it ourselves. Please call your bank's helpline or go to a branch "
        "now. If money is missing, ask them to block your account. Don't share any code or PIN with anyone.",
        L: "Apnar message amra peyechi, kintu nijera check korte parini. Ekhoni bank er helpline e call korun ba branch e "
        "jan. Taka hariye gele account block korte bolun. Karo sathe kono code ba PIN share korben na.",
        B: "আপনার বার্তা আমরা পেয়েছি, কিন্তু নিজেরা যাচাই করতে পারিনি। এখনই ব্যাংকের হেল্পলাইনে ফোন করুন বা শাখায় যান। টাকা হারিয়ে "
        "গেলে অ্যাকাউন্ট ব্লক করতে বলুন। কারও সঙ্গে কোনো কোড বা PIN শেয়ার করবেন না।",
    },
    "NOTHING_TO_DO": {
        E: "Thank you for your message. There is nothing for us to do here. If money is missing or a payment looks wrong, "
        "write to us at any time.",
        L: "Message er jonno dhonnobad. Ekhane amader kichu korar nei. Taka hariye gele ba kono payment bhul mone hole "
        "jekono shomoy likhun.",
        B: "বার্তার জন্য ধন্যবাদ। এখানে আমাদের কিছু করার নেই। টাকা হারালে বা কোনো লেনদেন ভুল মনে হলে যেকোনো সময় লিখুন।",
    },
}


def ready_text(name: str, language: Language | str, **values: str) -> str:
    return _TEXTS[name][Language(language)].format(**values)
