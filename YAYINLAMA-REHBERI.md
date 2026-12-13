# AğDrop Ücretsiz Web Sitesi Olarak Yayınlama Rehberi

AğDrop artık **Bulut Modu** ve **Özel Oda Kodu** desteğiyle tamamen internette ücretsiz yayınlanmaya hazırdır:
- **Aynı Wi-Fi / dış IP**'deki cihazlar otomatik olarak sadece birbirini görür (yabancılar cihazlarınızı görmez).
- **Farklı ağdaki cihazlar** (ör. Windows telefon USB paylaşımında, Debian 12 ev Wi-Fi'sinde) üstteki **Oda** butonuna basıp aynı kodu (ör. `evim` veya `482915`) girdiğinde anında eşleşir!
- Debian 12 GTK3 masaüstü uygulamasında da **Sunucu** kutusuna `https://...` adresini, **Oda** kutusuna aynı kodu yazarak doğrudan bağlanabilirsiniz.

---

## Yöntem 1: Hugging Face Spaces (En Kolay — Kredi Kartı Yok, 48 Saat Uyanık Kalır)

GitHub bile gerektirmez, dosyaları doğrudan tarayıcıdan yükleyebilirsiniz:

1. [huggingface.co](https://huggingface.co) adresinde ücretsiz hesap açın.
2. Sağ üstten **New Space** tıklayın:
   - **Space name:** `agdrop` (veya istediğiniz isim)
   - **Space SDK:** **Docker** → şablon olarak **Blank** seçin
   - **Visibility:** Public (veya Private)
   - **Hardware:** `CPU basic · 2 vCPU · 16 GB · FREE`
   - **Create Space** tıklayın.
3. Space sayfasında **Files** sekmesine girin → **Add file → Upload files** ile şu dosya/klasörleri yükleyin:
   - `Dockerfile`
   - `server.py`
   - `qr_svg.py`
   - `mdns.py`
   - `public/` klasörü (içindeki `index.html`, `style.css`, `app.js`, `favicon.svg`, `manifest.json`)
4. **Commit changes to main** deyin. ~30 saniye içinde otomatik derlenip yayına alınır!
5. Sağ üstteki **Embed this Space → Direct URL** linkiniz (`https://kullaniciadiniz-agdrop.hf.space`) artık canlı web sitenizdir!

---

## Yöntem 2: Render.com (GitHub Üzerinden Ücretsiz)

1. Bu klasörü ücretsiz bir **GitHub** deposuna yükleyin (`Dockerfile`, `render.yaml`, `requirements.txt`, `server.py`, `qr_svg.py`, `mdns.py`, `public/`).
2. [render.com](https://render.com) adresinde GitHub ile ücretsiz giriş yapın.
3. **New → Web Service** (veya **Blueprint**) tıklayın ve GitHub deponuzu seçin:
   - **Runtime:** Python 3
   - **Build Command:** *(boş bırakın)*
   - **Start Command:** `python3 server.py`
   - **Instance Type:** Free
4. **Create Web Service** deyin; ~1 dakika içinde `https://agdrop-xxxx.onrender.com` adresiniz hazır olur!

> **Not:** Render ücretsiz planda 15 dakika kimse girmezse uyku moduna geçer (tekrar açınca ~30 saniyede uyanır). Daha az uyuma için **Yöntem 1 (Hugging Face Spaces)** önerilir.
