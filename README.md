# NetChronos

**NetChronos**, OMEN Gaming Hub estetiğinde (koyu antrasit `#0d0f14` / `#151821`, elektrik kırmızısı `#ff2e4c`, siber camgöbeği `#00e5ff`, cam efektli kartlar ve dairesel göstergeler) çalışan, masaüstü tabanlı bir sistem izleme, donanım tanı, güvenli temizlik, benchmark ve AI anomali tespiti uygulamasıdır.

## Özellikler (Faz 1)
- **Sıfır Hardcode Donanım Algılama:** NVIDIA GPU varsa `pynvml` (`nvidia-ml-py`), yoksa Windows `WMI` / CIM fallback mekanizmasıyla AMD, Intel veya sanal GPU'ları çökmeden algılar.
- **Vitals (Canlı Telemetri):** CPU (toplam & çekirdek bazlı), RAM, Swap, GPU, VRAM, Disk I/O, Ağ trafiği ve sıcaklık metriklerini WebSocket (`/ws/metrics`) üzerinden saniyelik canlı günceller.
- **Diagnostics (Donanım Tanı):**
  - Windows `powercfg /batteryreport` ayrıştırıcı (batarya sağlık %, döngü sayısı, tasarım/tam şarj kapasitesi; masaüstü sistemleri hatasız yönetir).
  - `sounddevice` ile mikrofon cihaz listesi ve RMS/peak dBFS seviye testi.
  - `opencv-python` ile kamera erişim, çözünürlük ve parlaklık (kapak kapalı uyarısı) kontrolü.
- **Optimizer (Güvenli Temizlik):** `%TEMP%`, `C:\Windows\Temp`, tarayıcı önbellekleri ve büyük/eski İndirilenler dosyalarını önce tarar ve listeler. **Kullanıcı onayı olmadan hiçbir dosya silmez**, kilitli/kullanımda olan dosyaları güvenle atlar.
- **Benchmark:** 5–10 saniyelik hafif CPU, RAM (NumPy bant genişliği) ve Disk okuma/yazma testi + 0–100 sistem skoru.
- **AI Radar:** `scikit-learn` **Isolation Forest** ile canlı anomali tespiti, 0–100 Sistem Sağlık Skoru ve WAL modunda SQLite zaman serisi kayıt katmanı.

## Klasör Yapısı
```text
netchronos/
├── main.py                      # FastAPI + pywebview masaüstü başlatıcısı
├── requirements.txt             # Proje bağımlılıkları
├── .gitignore
├── README.md
├── backend/
│   ├── __init__.py
│   ├── api.py                   # REST API + /ws/metrics WebSocket
│   ├── collector.py             # CPU/RAM/GPU/Disk/Ağ/Sıcaklık toplayıcı
│   ├── diagnostics.py           # Batarya, mikrofon ve kamera tanı modülü
│   ├── benchmark.py             # CPU, RAM, Disk benchmark motoru
│   ├── cleaner.py               # Güvenli tarama ve onaylı temizleme
│   ├── db.py                    # SQLite (WAL) zaman serisi veritabanı
│   └── ml_engine.py             # Isolation Forest anomali & sağlık skoru
└── ui/
    ├── index.html               # 5 sekmeli arayüz
    ├── styles.css               # OMEN koyu tema & glassmorphism
    └── app.js                   # WebSocket ve API istemcisi
```

## Kurulum (Sanal Ortam / `venv`)

Windows PowerShell üzerinden proje kök dizininde:

```powershell
# 1. Sanal ortamı oluştur
python -m venv venv

# 2. Sanal ortamı etkinleştir
.\venv\Scripts\Activate.ps1

# 3. Bağımlılıkları kur
pip install --upgrade pip
pip install -r requirements.txt
```

> **Not:** `wmi` ve `pywin32` paketleri yalnızca Windows'ta otomatik kurulur; diğer platformlarda `try/except` fallback mekanizması devreye girer.

## Çalıştırma

Sanal ortam aktifken:

```powershell
# Masaüstü penceresi (pywebview) olarak başlat
python main.py

# İsteğe bağlı: Yalnızca web sunucusu modunda başlat (tarayıcıda http://127.0.0.1:8765)
python main.py --headless
```

## Güvenlik ve Veri Notları
- Tüm zaman serisi verileri `data/netchronos.db` (SQLite WAL) dosyasında, eğitilen AI modeli ise `models/isolation_forest.pkl` dosyasında saklanır.
- `venv/`, `data/`, `models/`, `__pycache__/`, `*.db` ve `*.pkl` `.gitignore` içine eklenmiştir.
- Temizlik modülü yalnızca bilinen güvenli klasörler içindeki, kullanıcının açıkça onayladığı (`confirm: true`) dosyaları siler.
