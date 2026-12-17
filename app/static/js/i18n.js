(function() {
  'use strict';

  var STORAGE_KEY = 'biteflow_lang';
  var origTextMap = new WeakMap();
  var origAttrMap = new WeakMap();
  var origTitle = document.title;
  var isApplying = false;
  var observer = null;
  var obsTimer = null;

  var DICT = {
    // Navbar & Footer
    'Skip to main content': 'Ana içeriğe atla',
    'Explore': 'Keşfet',
    'My Orders': 'Siparişlerim',
    'Manager Portal': 'Restoran Paneli',
    'Admin Panel': 'Yönetici Paneli',
    'Profile': 'Profil',
    'Sign Out': 'Çıkış Yap',
    'Sign In': 'Giriş Yap',
    'Create Account': 'Hesap Oluştur',
    'PostgreSQL Queries Executed on This Page': 'Bu Sayfada Çalıştırılan PostgreSQL Sorguları',

    // Home / Storefront
    'Fast Delivery & Self Pick-up · Group 15': 'Hızlı Teslimat & Gel-Al · Grup 15',
    'Delicious food, ordered in seconds.': 'Lezzetli yemekler, saniyeler içinde kapında.',
    'Filter local kitchens by cuisine, district, and delivery method. Unlock active menu discounts, coordinate-based ETAs, and verified order reviews.': 'Yerel mutfakları mutfak türü, ilçe ve teslimat yöntemine göre filtreleyin. Aktif menü indirimlerini, koordinat bazlı teslimat sürelerini ve doğrulanmış sipariş yorumlarını keşfedin.',
    'Search restaurant, dish, cuisine, or district...': 'Restoran, yemek, mutfak veya ilçe ara...',
    'Search': 'Ara',
    'Partner Kitchens': 'Anlaşmalı Mutfak',
    'Available Dishes': 'Aktif Yemek',
    'Orders Served': 'Tamamlanan Sipariş',
    '1. Pick a Kitchen': '1. Mutfağı Seç',
    'Browse top-rated local restaurants by cuisine, location, and minimum order.': 'Yüksek puanlı yerel restoranları mutfak, konum ve minimum sepete göre inceleyin.',
    '2. Customize & Save': '2. Seç & Tasarruf Et',
    'Apply live percentage discounts and choose saved addresses or self pick-up.': 'Canlı yüzdeli indirimlerden yararlanın, kayıtlı adres veya gel-al seçin.',
    '3. Track Live Delivery': '3. Canlı Takip Et',
    'Follow every step from Order Confirmed to Delivered and share verified reviews.': 'Sipariş Onaylandı adımından Teslim Edildi aşamasına kadar takip edip yorum paylaşın.',
    'Featured Kitchens': 'Öne Çıkan Mutfaklar',
    'Sort:': 'Sırala:',
    'Highest Rated': 'En Yüksek Puan',
    'Lowest Min. Order': 'En Düşük Min. Sepet',
    'Most Dishes': 'En Çok Ürün',
    'Name (A–Z)': 'İsim (A–Z)',
    'Clear Filters': 'Filtreleri Temizle',
    'Filter by Cuisine': 'Mutfağa Göre Filtrele',
    'All Cuisines': 'Tüm Mutfaklar',
    'Filter by Delivery Option': 'Teslimat Yöntemine Göre Filtrele',
    'All Delivery Types': 'Tüm Teslimat Türleri',
    'Filter by Working Hours, Rating & Min. Order': 'Çalışma Saati, Puan ve Min. Sepete Göre Filtrele',
    'Open Now': 'Şu An Açık',
    'Any Rating': 'Tüm Puanlar',
    'Any Min. Order': 'Tüm Min. Sepetler',
    'View Menu & Order': 'Menüyü Gör & Sipariş Ver',
    'No restaurants matched your filters': 'Filtrelerinize uygun restoran bulunamadı',
    'Try clearing filters or searching another district or cuisine.': 'Filtreleri temizleyip başka bir ilçe veya mutfak aramayı deneyin.',
    'Show All Restaurants': 'Tüm Restoranları Göster',
    'Open · 24 Hours': 'Açık · 24 Saat',
    'Closed Today': 'Bugün Kapalı',

    // Delivery types, payment methods, categories, days, statuses
    'Platform carrier': 'Platform kuryesi',
    'Restaurant carrier': 'Restoran kuryesi',
    'Pick up': 'Gel-Al',
    'Self Pick-up': 'Gel-Al',
    'Self Pick-up at Restaurant': 'Restorandan Gel-Al',
    'Online': 'Online Ödeme',
    'Card at the door': 'Kapıda Kart',
    'Cash at the door': 'Kapıda Nakit',
    'Main Course': 'Ana Yemek',
    'Drinks': 'İçecekler',
    'Sweets': 'Tatlılar',
    'Other': 'Diğer',
    'Order Confirmed': 'Sipariş Onaylandı',
    'Preparing': 'Hazırlanıyor',
    'On the way': 'Yolda',
    'Delivered': 'Teslim Edildi',
    'Cancelled by customer': 'Müşteri tarafından iptal edildi',
    'Cancelled by restaurant': 'Restoran tarafından iptal edildi',
    'Cancelled because of carrier problems': 'Kurye sorunu nedeniyle iptal edildi',
    'Monday': 'Pazartesi',
    'Tuesday': 'Salı',
    'Wednesday': 'Çarşamba',
    'Thursday': 'Perşembe',
    'Friday': 'Cuma',
    'Saturday': 'Cumartesi',
    'Sunday': 'Pazar',
    'Mon:': 'Pzt:',
    'Tue:': 'Sal:',
    'Wed:': 'Çar:',
    'Thu:': 'Per:',
    'Fri:': 'Cum:',
    'Sat:': 'Cmt:',
    'Sun:': 'Paz:',
    'Closed': 'Kapalı',

    // Restaurant Detail Page
    'Back to all restaurants': 'Tüm restoranlara dön',
    'Delivery Options:': 'Teslimat Seçenekleri:',
    'Working Hours (7 Days)': 'Çalışma Saatleri (7 Gün)',
    'All Categories': 'Tüm Kategoriler',
    'Active Discounts': 'Aktif İndirimler',
    'Menu Products': 'Menü Ürünleri',
    'Sold Out': 'Tükendi',
    'No products match this category.': 'Bu kategoriye uygun ürün bulunamadı.',
    'Your Order': 'Siparişiniz',
    'Total': 'Toplam',
    'Select products from the menu to start your order.': 'Sipariş vermek için menüden ürün seçin.',
    'Delivery Type': 'Teslimat Yöntemi',
    'Saved Delivery Address': 'Kayıtlı Teslimat Adresi',
    'No saved addresses yet.': 'Henüz kayıtlı adres yok.',
    'Add one in Profile →': 'Profilden ekle →',
    'Payment Method': 'Ödeme Yöntemi',
    'Place Order': 'Siparişi Ver',
    'Currently Closed': 'Şu An Kapalı',
    'Sign In as Customer to Order': 'Sipariş Vermek İçin Müşteri Girişi Yap',
    'Every review is linked 1:1 to a Delivered order (submitted from My Orders).': 'Her yorum, Teslim Edildi durumundaki bir siparişe 1:1 bağlıdır (Siparişlerim sayfasından eklenir).',
    'No written comment.': 'Yazılı yorum yok.',
    'No reviews yet for this restaurant.': 'Bu restoran için henüz yorum yapılmamış.',

    // My Orders Page
    'Edit or cancel orders in Order Confirmed status, track live progress, and review your Delivered orders.': 'Sipariş Onaylandı durumundaki siparişleri düzenleyin veya iptal edin, canlı durumu takip edin ve teslim edilen siparişleri değerlendirin.',
    '+ New Order': '+ Yeni Sipariş',
    'Products:': 'Ürünler:',
    'Location:': 'Konum:',
    'Edit Payment Method': 'Ödeme Yöntemini Düzenle',
    'Edit Payment Method / Delivery Address': 'Ödeme Yöntemini / Adresi Düzenle',
    'Delivery Address': 'Teslimat Adresi',
    'Update Order': 'Siparişi Güncelle',
    'Cancel Order': 'Siparişi İptal Et',
    'Reason for cancelling (required)...': 'İptal nedeni (zorunlu)...',
    'Confirm Cancellation': 'İptali Onayla',
    'More than 1 hour has passed since ordering without delivery. Per platform policy, you may cancel this order.': 'Siparişten itibaren 1 saatten fazla süre geçti ve teslimat yapılmadı. Platform kuralı gereği bu siparişi iptal edebilirsiniz.',
    'Reason (e.g. Order delayed over 1 hour)': 'Neden (ör. Sipariş 1 saatten fazla gecikti)',
    'Cancel Delayed Order (>1h)': 'Gecikmiş Siparişi İptal Et (>1s)',
    'Cancellation Reason:': 'İptal Nedeni:',
    'Not specified': 'Belirtilmedi',
    'Your Review:': 'Yorumunuz:',
    'Delete Review': 'Yorumu Sil',
    'Edit Review': 'Yorumu Düzenle',
    'Rating': 'Puan',
    'Comment': 'Yorum',
    'Save Review': 'Yorumu Kaydet',
    'Leave a Restaurant Review for this Order': 'Bu Sipariş İçin Restoran Yorumu Bırak',
    'Rating (1–5)': 'Puan (1–5)',
    'Comment (Optional)': 'Yorum (İsteğe bağlı)',
    'How was the food and delivery?': 'Yemek ve teslimat nasıldı?',
    'Submit Review': 'Yorumu Gönder',
    'No orders yet': 'Henüz sipariş yok',
    'Explore our restaurants and place your first order.': 'Restoranları keşfedin ve ilk siparişinizi verin.',
    'Explore Restaurants': 'Restoranları Keşfet',

    // Profile Page
    'Account Profile': 'Hesap Profili',
    'Account Details': 'Hesap Bilgileri',
    'First Name': 'Ad',
    'Middle Name (Optional)': 'İkinci Ad (İsteğe bağlı)',
    'Last Name': 'Soyad',
    'Email': 'E-posta',
    'Phone Number': 'Telefon Numarası',
    'Gender': 'Cinsiyet',
    'Male': 'Erkek',
    'Female': 'Kadın',
    'Other': 'Diğer',
    'Prefer not to say': 'Belirtmek istemiyorum',
    'Save Account Changes': 'Hesap Değişikliklerini Kaydet',
    'Change Password': 'Şifre Değiştir',
    'Current Password': 'Mevcut Şifre',
    'New Password (min 6 chars)': 'Yeni Şifre (en az 6 karakter)',
    'Confirm New Password': 'Yeni Şifreyi Onayla',
    'Update Password': 'Şifreyi Güncelle',
    'Remove': 'Kaldır',
    'Edit Address': 'Adresi Düzenle',
    'Title': 'Başlık',
    'Province': 'İl',
    'District': 'İlçe',
    'Subdistrict': 'Semt / Bucak',
    'Neighborhood': 'Mahalle',
    'Street': 'Cadde / Sokak',
    'Building No': 'Bina No',
    'Floor': 'Kat',
    'Details': 'Tarif / Detay',
    'Save Address Update': 'Adresi Güncelle',
    '+ Add New Delivery Address': '+ Yeni Teslimat Adresi Ekle',
    'Title (Optional)': 'Başlık (İsteğe bağlı)',
    'e.g. Dorm / Office': 'ör. Yurt / Ofis',
    'Details (Optional)': 'Adres Tarifi (İsteğe bağlı)',
    'Intercom / delivery notes': 'Zil / teslimat notu',
    'Save Address': 'Adresi Kaydet',
    'No saved payment methods yet.': 'Henüz kayıtlı ödeme yöntemi yok.',
    'Delete': 'Sil',
    'Edit Payment Method': 'Ödeme Yöntemini Düzenle',
    'Save': 'Kaydet',
    'Add': 'Ekle',
    'e.g. Mastercard ending in 1234': 'ör. 1234 ile biten Mastercard',

    // Map & Address Picker
    'Use My Location': 'Konumumu Kullan',
    'Satellite': 'Uydu',
    'Map View': 'Harita',
    'Search street, avenue, or neighborhood across Turkey...': 'Türkiye genelinde cadde, sokak veya mahalle ara...',
    'Search street or neighborhood...': 'Cadde veya mahalle ara...',
    'Type a province (all 81) or click/drag the map pin to auto-fill address fields.': 'İl yazın (81 il) veya adres alanlarını doldurmak için haritada pin bırakın / sürükleyin.',
    'Drag pin or pick province/district below.': 'Pini sürükleyin veya aşağıdan il/ilçe seçin.',
    'Pick from 81 provinces or drop a pin on the map.': '81 ilden seçin veya haritada konum işaretleyin.',
    'Select province (81), district, or pin exact kitchen coordinates for delivery ETA.': '81 ilden il/ilçe seçin veya teslimat süresi için mutfak konumunu işaretleyin.',
    'Primary Delivery Address (81 Provinces & Map Pin)': 'Birincil Teslimat Adresi (81 İl ve Harita)',
    'Province (All 81)': 'İl (81 İl)',
    'Resolving street & neighborhood...': 'Cadde ve mahalle çözümleniyor...',
    'Pinned': 'İşaretlendi',
    'Loading neighborhoods & centering map...': 'Mahalleler yükleniyor ve harita odaklanıyor...',
    'neighborhoods ready': 'mahalle listelendi',
    'districts': 'ilçe',
    'Select a district first to list official subdistricts & neighborhoods.': 'Resmi semt ve mahalleleri listelemek için önce ilçe seçin.',
    'Select a district first to list official neighborhoods.': 'Resmi mahalleleri listelemek için önce ilçe seçin.',
    'No street/place found. Try clicking on the map.': 'Sokak veya yer bulunamadı. Haritaya tıklamayı deneyin.',
    'Address filled from map search.': 'Adres harita aramasından dolduruldu.',
    'Detecting current location...': 'Mevcut konum algılanıyor...',
    'Geolocation is not supported in this browser.': 'Tarayıcı konum özelliğini desteklemiyor.',
    'Location permission denied or unavailable.': 'Konum izni reddedildi veya alınamadı.',
    'Coordinates saved; edit street or neighborhood manually if needed.': 'Koordinatlar kaydedildi; gerekirse cadde veya mahalleyi elle düzenleyin.',
    'Coordinates saved; offline fallback active.': 'Koordinatlar kaydedildi; çevrimdışı mod etkin.',

    // Login & Register & Forbidden
    'Fresh meals from Ankara’s best kitchens.': 'Türkiye’nin en iyi mutfaklarından taze lezzetler.',
    'Role-Based Portals': 'Rol Tabanlı Portallar',
    'Customer': 'Müşteri',
    'Explore kitchens, pin addresses on the map, track orders & review meals': 'Mutfakları keşfet, haritadan adres seç, siparişleri takip et ve yorum yap',
    'Restaurant Manager': 'Restoran Yöneticisi',
    'Manage menu products, discounts, working hours & incoming orders': 'Menü ürünlerini, indirimleri, çalışma saatlerini ve gelen siparişleri yönet',
    'Administrator': 'Sistem Yöneticisi',
    'System-wide management, review moderation & live SQL analytics': 'Sistem geneli yönetim, yorum moderasyonu ve canlı SQL analizleri',
    'you@example.com': 'ornek@eposta.com',
    'Welcome back': 'Tekrar hoş geldiniz',
    'Sign in with your Member email and password.': 'Üye e-postanız ve şifrenizle giriş yapın.',
    'Email (Username)': 'E-posta (Kullanıcı Adı)',
    'Password': 'Şifre',
    'Enter your password': 'Şifrenizi girin',
    'New to BiteFlow?': 'BiteFlow’da yeni misiniz?',
    'Create a customer account': 'Müşteri hesabı oluştur',
    'Create Customer Account': 'Müşteri Hesabı Oluştur',
    'Phone Number (Digits Only)': 'Telefon Numarası (Sadece Rakam)',
    'Password (min 6 characters)': 'Şifre (en az 6 karakter)',
    'Already registered?': 'Zaten kayıtlı mısınız?',
    'Sign in': 'Giriş yap',
    '403 — Access Restricted': '403 — Erişim Kısıtlı',
    'Return to Storefront': 'Ana Sayfaya Dön',
    'Go to Admin Panel': 'Yönetici Paneline Git',
    'Go to Manager Portal': 'Restoran Paneline Git',
    'View My Orders': 'Siparişlerimi Gör',

    // Admin & Manager Navigation & Pages
    'Dashboard': 'Genel Bakış',
    'Restaurants': 'Restoranlar',
    'Orders': 'Siparişler',
    'Reviews': 'Yorumlar',
    'Members & Managers': 'Üyeler & Yöneticiler',
    'Overview & Hours': 'Genel Bakış & Saatler',
    'Menu Products': 'Menü Ürünleri',
    'Incoming Orders': 'Gelen Siparişler',
    'Past Orders': 'Geçmiş Siparişler',
    'Admin Dashboard & SQL Insights': 'Yönetici Paneli & SQL Analizleri',
    'Total Revenue (Non-Cancelled)': 'Toplam Gelir (İptaller Hariç)',
    'Total Orders': 'Toplam Sipariş',
    'Partner Restaurants': 'Kayıtlı Restoran',
    'Registered Members': 'Kayıtlı Üye',
    'Show SQL Query': 'SQL Sorgusunu Göster',
    'Manage Restaurants': 'Restoranları Yönet',
    'Restaurant Name': 'Restoran Adı',
    'Min. Order (TL)': 'Min. Sepet (TL)',
    'Cuisines (comma-separated)': 'Mutfaklar (virgülle ayırın)',
    'Delivery Types': 'Teslimat Yöntemleri',
    '+ Add Restaurant': '+ Restoran Ekle',
    'All': 'Tümü',
    'Active': 'Aktif',
    'Passive': 'Pasif',
    'Available': 'Mevcut',
    'Deactivate': 'Pasife Al',
    'Restore': 'Geri Yükle',
    'Edit': 'Düzenle',
    'Save Update': 'Güncellemeyi Kaydet',
    'Manage Products': 'Ürünleri Yönet',
    '+ Add Product': '+ Ürün Ekle',
    'Product Name': 'Ürün Adı',
    'Price (TL)': 'Fiyat (TL)',
    'Description': 'Açıklama',
    'Enable': 'Aktifleştir',
    'Base Price': 'Temel Fiyat',
    'Enable Discount (%)': 'İndirimi Aç (%)',
    'Manage All Orders': 'Tüm Siparişleri Yönet',
    'Update': 'Güncelle',
    'Cancellation reason (required)': 'İptal nedeni (zorunlu)',
    'Moderate Restaurant Reviews': 'Restoran Yorumlarını Yönet',
    'Members & Restaurant Managers': 'Üyeler & Restoran Yöneticileri',
    'Ban': 'Yasakla',
    'Unban': 'Yasağı Kaldır',
    'PASSIVE': 'PASİF',
    'BANNED': 'YASAKLI',
    'System Administrator': 'Sistem Yöneticisi',
    'Unassigned Member': 'Atanmamış Üye',
    'Current user': 'Mevcut kullanıcı',
    'Restaurant Revenue': 'Restoran Geliri',
    'Derived Average Rating': 'Hesaplanan Ortalama Puan',
    'Weekly Working Hours': 'Haftalık Çalışma Saatleri',
    'Save Working Hours': 'Çalışma Saatlerini Kaydet',
    'Incoming Orders (Active)': 'Gelen Siparişler (Aktif)',
    'Past Orders (Completed & Cancelled)': 'Geçmiş Siparişler (Tamamlanan & İptaller)',
    'View Past Orders →': 'Geçmiş Siparişleri Gör →',
    '← Back to Incoming Orders': '← Gelen Siparişlere Dön',
    'No past orders yet.': 'Henüz geçmiş sipariş yok.',
    'No orders found.': 'Sipariş bulunamadı.',
    'No reviews found.': 'Yorum bulunamadı.',
    'No products found.': 'Ürün bulunamadı.',
    'No restaurants found.': 'Restoran bulunamadı.'
  };

  var ATTR_NAMES = ['placeholder', 'aria-label', 'title', 'data-confirm'];

  function translateDynamic(str) {
    var s = str.trim();
    if (!s) return null;
    if (Object.prototype.hasOwnProperty.call(DICT, s)) return DICT[s];

    var m;
    if ((m = s.match(/^Open · Until (\d{2}:\d{2})$/))) return 'Açık · ' + m[1] + '\'e kadar';
    if ((m = s.match(/^Closed · Opens (\d{2}:\d{2})$/))) return 'Kapalı · ' + m[1] + '\'de açılır';
    if ((m = s.match(/^(\d+) of (\d+) kitchens$/))) return m[2] + ' mutfaktan ' + m[1] + ' tanesi';
    if ((m = s.match(/^(\d+) dishes$/))) return m[1] + ' yemek';
    if ((m = s.match(/^(\d+) items$/))) return m[1] + ' ürün';
    if ((m = s.match(/^\((\d+) reviews\)$/))) return '(' + m[1] + ' yorum)';
    if ((m = s.match(/^Min\. (\d+(?:\.\d+)?) TL$/))) return 'Min. ' + m[1] + ' TL';
    if ((m = s.match(/^Minimum order: (.+)$/))) return 'Minimum sepet: ' + m[1];
    if ((m = s.match(/^Select items above \(min\. (.+) TL\)\.$/))) return 'Yukarıdan ürün seçin (min. ' + m[1] + ' TL).';
    if ((m = s.match(/^Add (.+) TL more to reach minimum order$/))) return 'Minimum sepet için ' + m[1] + ' TL daha ekleyin';
    if (s === 'Minimum order met — ready to place order!') return 'Minimum sepet tutarı karşılandı — siparişe hazır!';
    if ((m = s.match(/^Placed on (.+) · Est\. (\d+) min$/))) return 'Sipariş zamanı: ' + m[1] + ' · Tahmini ' + m[2] + ' dk';
    if ((m = s.match(/^Reason: (.+)$/))) return 'Neden: ' + m[1];
    if ((m = s.match(/^Order #(\d+) — (.+)$/))) return 'Sipariş #' + m[1] + ' — ' + m[2];
    if ((m = s.match(/^· Order #(\d+)$/))) return '· Sipariş #' + m[1];
    if ((m = s.match(/^All Restaurants \((\d+)\)$/))) return 'Tüm Restoranlar (' + m[1] + ')';
    if ((m = s.match(/^All Products \((\d+)\)$/))) return 'Tüm Ürünler (' + m[1] + ')';
    if ((m = s.match(/^Orders \((\d+)\)$/))) return 'Siparişler (' + m[1] + ')';
    if ((m = s.match(/^All Reviews \((\d+)\)$/))) return 'Tüm Yorumlar (' + m[1] + ')';
    if ((m = s.match(/^All Members \((\d+)\)$/))) return 'Tüm Üyeler (' + m[1] + ')';
    if ((m = s.match(/^Saved Delivery Addresses \((\d+)\)$/))) return 'Kayıtlı Teslimat Adresleri (' + m[1] + ')';
    if ((m = s.match(/^Saved Payment Methods \((\d+)\)$/))) return 'Kayıtlı Ödeme Yöntemleri (' + m[1] + ')';
    if ((m = s.match(/^Verified Order Reviews \((\d+)\)$/))) return 'Doğrulanmış Sipariş Yorumları (' + m[1] + ')';
    if ((m = s.match(/^Manager Portal — (.+)$/))) return 'Restoran Paneli — ' + m[1];
    if ((m = s.match(/^(.+) — BiteFlow$/))) return trText(m[1]) + ' — BiteFlow';
    return null;
  }

  function trText(str) {
    var translated = translateDynamic(str);
    return translated !== null ? translated : str;
  }

  function shouldSkipNode(node) {
    var el = node.nodeType === 1 ? node : node.parentElement;
    if (!el) return true;
    if (el.closest('script, style, pre, code, .sql-code, .geo-coord-pill, .brand, [data-no-i18n], .ac-menu')) {
      return true;
    }
    return false;
  }

  function applyTextNode(node, lang) {
    if (!node || !node.nodeValue || !node.nodeValue.trim()) return;
    if (shouldSkipNode(node)) return;

    if (!origTextMap.has(node)) {
      origTextMap.set(node, node.nodeValue);
    }
    var orig = origTextMap.get(node);
    if (lang === 'en') {
      if (node.nodeValue !== orig) node.nodeValue = orig;
      return;
    }
    var trimmed = orig.trim();
    var translated = translateDynamic(trimmed);
    if (translated !== null) {
      var leading = orig.match(/^\s*/)[0];
      var trailing = orig.match(/\s*$/)[0];
      var nextVal = leading + translated + trailing;
      if (node.nodeValue !== nextVal) node.nodeValue = nextVal;
    }
  }

  function applyAttributes(el, lang) {
    if (!el || el.nodeType !== 1 || shouldSkipNode(el)) return;
    var store = origAttrMap.get(el);
    if (!store) {
      store = {};
      for (var i = 0; i < ATTR_NAMES.length; i++) {
        var a = ATTR_NAMES[i];
        if (el.hasAttribute(a)) store[a] = el.getAttribute(a);
      }
      origAttrMap.set(el, store);
    }
    for (var j = 0; j < ATTR_NAMES.length; j++) {
      var attr = ATTR_NAMES[j];
      if (!Object.prototype.hasOwnProperty.call(store, attr)) continue;
      var orig = store[attr];
      if (lang === 'en') {
        if (el.getAttribute(attr) !== orig) el.setAttribute(attr, orig);
      } else {
        var trVal = translateDynamic(orig);
        if (trVal !== null && el.getAttribute(attr) !== trVal) {
          el.setAttribute(attr, trVal);
        }
      }
    }
  }

  function applyToTree(root, lang) {
    if (!root) return;
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, null, false);
    var node;
    while ((node = walker.nextNode())) {
      if (node.nodeType === 1) {
        applyAttributes(node, lang);
      } else if (node.nodeType === 3) {
        applyTextNode(node, lang);
      }
    }
  }

  function updateToggleUI(lang) {
    var btn = document.getElementById('langToggle');
    if (btn) {
      btn.setAttribute('aria-pressed', lang === 'tr' ? 'true' : 'false');
      btn.querySelectorAll('[data-lang-opt]').forEach(function(opt) {
        opt.classList.toggle('active', opt.getAttribute('data-lang-opt') === lang);
      });
    }
    document.documentElement.setAttribute('lang', lang);
  }

  function apply(lang) {
    if (isApplying) return;
    isApplying = true;
    try {
      var activeLang = lang || getLang();
      updateToggleUI(activeLang);
      document.title = activeLang === 'tr' ? trText(origTitle) : origTitle;
      if (document.body) {
        applyToTree(document.body, activeLang);
      }
    } finally {
      isApplying = false;
    }
  }

  function getLang() {
    try {
      return localStorage.getItem(STORAGE_KEY) === 'tr' ? 'tr' : 'en';
    } catch (e) {
      return 'en';
    }
  }

  function setLang(lang) {
    var next = lang === 'tr' ? 'tr' : 'en';
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch (e) {}
    apply(next);
  }

  window.BiteFlowI18n = {
    getLang: getLang,
    setLang: setLang,
    apply: apply,
    tr: function(msg) {
      return getLang() === 'tr' ? trText(msg) : msg;
    }
  };

  document.addEventListener('DOMContentLoaded', function() {
    origTitle = document.title;
    var btn = document.getElementById('langToggle');
    if (btn) {
      btn.addEventListener('click', function() {
        setLang(getLang() === 'tr' ? 'en' : 'tr');
      });
    }
    apply(getLang());

    if (window.MutationObserver && document.body) {
      observer = new MutationObserver(function() {
        if (isApplying || getLang() !== 'tr') return;
        clearTimeout(obsTimer);
        obsTimer = setTimeout(function() {
          apply('tr');
        }, 40);
      });
      observer.observe(document.body, { childList: true, subtree: true });
    }
  });
})();
