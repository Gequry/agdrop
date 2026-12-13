# AğDrop — Yerel Ağ Dosya ve Mesaj Paylaşımı

Aynı Wi-Fi / LAN ağındaki telefon, tablet, laptop ve masaüstü bilgisayarların birbirlerine **yüksek hızda dosya ve mesaj** göndermesi için tasarlanmış, sade ve eski cihazlara uyumlu yerel web uygulamasıdır.

## Öne Çıkan Özellikler

- **Sıfır Kurulum & Tamamen Yerel:** Harici kütüphane, CDN veya internet bağlantısı gerektirmez. Yalnızca yerleşik Python 3 ile çalışır.
- **Eski Cihazlar İçin Yüksek Performans:**
  - ES5 uyumlu saf JavaScript, toplam ~67 KB ön yüz boyutu (React/Vue/Bootstrap yok).
  - Dosyalar 64 KB parçalar halinde akışla (streaming) aktarılır; eski telefonlarda RAM şişmesi veya çökme yaşanmaz.
  - Gerçek zamanlı SSE (Server-Sent Events) kullanır; desteklemeyen çok eski tarayıcılarda otomatik olarak hafif sorgulama (polling) moduna geçer.
  - Ağır blur/gölge animasyonları yerine düşük CPU kullanan `transform` + `opacity` radar dalgaları ve canlı kalp atışı göstergesi içerir.
- **PairDrop Tarzı Kullanım:**
  - Aynı ağdaki cihazları otomatik keşfeder ve cihaz türüne göre (Telefon / Tablet / Bilgisayar) gösterir.
  - Tek tıkla dosya veya mesaj gönderimi, bilgisayarda doğrudan cihaz simgesinin üzerine sürükle-bırak desteği ve "Tüm Cihazlara Gönder" özelliği.
  - Çevrimdışı yerleşik **QR Kod** ile telefon/tabletlerin saniyeler içinde bağlanması.
  - Gelen kutusu (oturum geçmişi), tek tıkla kopyalama, açık/koyu tema ve özelleştirilebilir cihaz adı.

## Nasıl Başlatılır?

1. `baslat.bat` dosyasına çift tıklayın (veya terminalde `python server.py` çalıştırın).
2. Konsolda görünen yerel ağ adresini (ör. `http://192.168.1.X:8080`) aynı ağdaki diğer cihazların tarayıcısında açın veya sağ üstteki **Bağlan (QR)** butonundan kodu okutun.
3. Farklı port kullanmak için: `python server.py 9090` veya `baslat.bat 9090`.

> **Not:** Windows Güvenlik Duvarı ilk çalıştırmada izin isterse, aynı ağdaki diğer cihazların erişebilmesi için **Özel ağlar** için izin verin.
