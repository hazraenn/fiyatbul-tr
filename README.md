# FiyatBul TR — GitHub Actions ile Android APK

Bu paket, **FiyatBul TR** arayüzünü (tüm görseller gömülü halde) Capacitor kullanarak Android APK'ya dönüştürmek için hazırdır.

## Dosya Yapısı
- `www/index.html` — FiyatBul TR arayüzü (değiştirilmemiş, tüm görseller dahil)
- `package.json` & `capacitor.config.json` — Capacitor Android yapılandırması
- `.github/workflows/build-apk.yml` — GitHub üzerinde otomatik APK derleme iş akışı
- `backend/fiyatbul_backend.py` — İsteğe bağlı, izinli XML/JSON feed tabanlı FastAPI backend iskeleti

## GitHub'da APK Nasıl Oluşturulur?
1. GitHub'da yeni bir **repo** oluşturun (ör. `fiyatbul-tr`).
2. Bu ZIP dosyasını bilgisayarınızda açın ve **tüm dosyaları** (gizli `.github` klasörü dahil!) repo'nuza yükleyin.
   - Web arayüzünden yüklerseniz `.github/workflows/build-apk.yml` dosyasını mutlaka eklediğinizden emin olun.
3. GitHub'da **Actions** sekmesine girin.
   - Otomatik başlamazsa **Build Android APK** → **Run workflow** butonuna tıklayın.
4. Derleme bittiğinde (~2-4 dk) ilgili çalışmaya tıklayıp **Artifacts** bölümünden **`FiyatBul-TR-APK`** dosyasını indirin.
5. ZIP içinden çıkan `app-debug.apk` dosyasını Android telefonunuza kurun.

> **Not:** Üretilen APK test/kurulum amaçlı **debug imzalıdır**. Google Play Store'a yüklemek için imzalı release APK/AAB (keystore) oluşturmanız gerekir.
