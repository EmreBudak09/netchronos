<h1 align="center">NETCHRONOS</h1>

<p align="center">
  <strong>OMEN Gaming Hub estetiğinde masaüstü sistem izleme, donanım tanı, güvenli temizlik, benchmark ve AI anomali tespiti paketi.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12+-00e5ff?style=for-the-badge&logo=python&logoColor=white&labelColor=0d0f14" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/FastAPI-WebSocket-ff2e4c?style=for-the-badge&logo=fastapi&logoColor=white&labelColor=0d0f14" alt="FastAPI" />
  <img src="https://img.shields.io/badge/scikit--learn-Isolation%20Forest-00e5ff?style=for-the-badge&logo=scikitlearn&logoColor=white&labelColor=0d0f14" alt="scikit-learn" />
  <img src="https://img.shields.io/badge/SQLite-WAL%20Mode-ff2e4c?style=for-the-badge&logo=sqlite&logoColor=white&labelColor=0d0f14" alt="SQLite WAL" />
  <img src="https://img.shields.io/badge/Desktop-pywebview-00e5ff?style=for-the-badge&labelColor=0d0f14" alt="pywebview" />
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-ff2e4c?style=for-the-badge&logo=windows&logoColor=white&labelColor=0d0f14" alt="Windows" />
</p>

---

## Genel Bakış

**NetChronos**, koyu antrasit arka plan (`#0d0f14` / `#151821`), elektrik kırmızısı (`#ff2e4c`) ve siber camgöbeği (`#00e5ff`) vurgulara sahip cam efektli masaüstü arayüzüyle sisteminizin sağlığını gerçek zamanlı izler, donanım testleri yapar, güvenli temizlik sunar ve makine öğrenmesi ile olağandışı davranışları yakalar.

> **Sıfır Hardcode Prensibi:** Hangi bilgisayara kurulursa kurulsun (NVIDIA, AMD, Intel, masaüstü veya laptop) sistemin gerçek donanımını dinamik olarak algılar. NVIDIA GPU yoksa hata vermeden Windows `WMI` / `CIM` fallback mekanizmasına geçer.

## Ekran Görüntüleri

### System Vitals (Canlı Telemetri)
<p align="center">
  <img src="docs/assets/vitals.png" alt="NetChronos System Vitals" width="100%" />
</p>

### AI Anomaly Radar (Tahmin, Kök Neden & Anomali Geçmişi)
<p align="center">
  <img src="docs/assets/ai-radar.png" alt="NetChronos AI Anomaly Radar" width="100%" />
</p>

### Diğer Sekmeler
| Diagnostics | Optimizer | Benchmark |
| :---: | :---: | :---: |
| <img src="docs/assets/diagnostics.png" alt="Diagnostics" /> | <img src="docs/assets/optimizer.png" alt="Optimizer" /> | <img src="docs/assets/benchmark.png" alt="Benchmark" /> |

---

## Öne Çıkan Özellikler (Faz 1 + Faz 2)

| Sekme | Yetenekler |
| :--- | :--- |
| **Vitals** | CPU (toplam & çekirdek bazlı), RAM, Swap, GPU, VRAM, Disk I/O, Ağ trafiği ve sıcaklık metrikleri için WebSocket (`/ws/metrics`) tabanlı canlı dairesel göstergeler ve çift çizgili performans grafiği |
| **Diagnostics** | Windows `powercfg /batteryreport` ayrıştırıcı (sağlık %, döngü sayısı, tasarım/tam kapasite), `sounddevice` mikrofon seviye testi ve `opencv-python` kamera / kapak kapalı kontrolü |
| **Optimizer** | `%TEMP%`, `C:\Windows\Temp`, tarayıcı önbellekleri ve büyük/eski İndirilenler dosyaları için önizlemeli tarama; **yalnızca kullanıcı onayıyla (`confirm: true`)** güvenli silme, salt okunur temizleme ve kilitli dosya atlama |
| **Benchmark** | 5–10 saniyelik hafif CPU (tek/çoklu çekirdek hash & matematik), RAM (NumPy bant genişliği) ve Disk sıralı okuma/yazma testi + 0–100 sistem skoru ve geçmiş tablosu |
| **AI Radar** | `Isolation Forest` canlı anomali tespiti, 0–100 Sistem Sağlık Skoru, **SQLite'dan model eğitimi**, **5 dakika sonrası CPU/RAM tahmini**, **Anomali Kök Neden (en yoğun 5 süreç)** tablosu, **10 sn kontrollü demo stres testi** ve **tek dosyalık koyu tema HTML sistem raporu** |

---

## Mimari Akış

```mermaid
flowchart LR
    UI["pywebview Desktop UI<br/>(HTML / CSS / JS)"] <-->|"REST API & /ws/metrics"| API["FastAPI Server<br/>(backend/api.py)"]
    API --> COL["SystemCollector<br/>(psutil + NVML / WMI)"]
    API --> DIAG["Diagnostics & Report<br/>(powercfg / audio / OpenCV)"]
    API --> CLN["Safe Cleaner<br/>(Onaylı + Kilitli Dosya Koruması)"]
    API --> BENCH["Benchmark & Stress Demo<br/>(CPU / RAM / Disk)"]
    API --> ML["AnomalyEngine<br/>(Isolation Forest + 5m Tahmin)"]
    API --> DB[("SQLite (WAL Mode)<br/>data/netchronos.db")]
    ML --> MODEL[("models/anomaly_model.pkl")]
```

---

## Klasör Yapısı

```text
netchronos/
├── main.py                      # FastAPI arka plan sunucusu + pywebview masaüstü penceresi
├── requirements.txt             # Proje bağımlılıkları
├── .gitignore
├── README.md
├── docs/
│   └── assets/                  # README görselleri (banner & UI önizlemesi)
├── backend/
│   ├── __init__.py
│   ├── api.py                   # REST uçları + /ws/metrics canlı WebSocket
│   ├── collector.py             # CPU/RAM/GPU/Disk/Ağ/Sıcaklık + top 5 süreç (kök neden)
│   ├── diagnostics.py           # Batarya, mikrofon, kamera ve HTML rapor üretici
│   ├── benchmark.py             # Hızlı benchmark + kontrollü 10 sn stres testi
│   ├── cleaner.py               # Güvenli tarama ve onaylı silme motoru
│   ├── db.py                    # SQLite (WAL) zaman serisi kayıt katmanı
│   └── ml_engine.py             # Isolation Forest eğitimi, anomali skoru & 5 dk tahmin
└── ui/
    ├── index.html               # 5 sekmeli OMEN koyu tema arayüzü
    ├── styles.css               # Antrasit, elektrik kırmızısı & camgöbeği cam tasarım
    └── app.js                   # WebSocket canlı grafikler, API istemcisi & etkileşimler
```

---

## Kurulum (Sanal Ortam / `venv`)

Windows PowerShell üzerinden proje kök dizininde:

```powershell
# 1. Repoyu klonlayın
git clone https://github.com/<kullanici-adi>/netchronos.git
cd netchronos

# 2. Sanal ortamı oluşturun
python -m venv venv

# 3. Sanal ortamı etkinleştirin
.\venv\Scripts\Activate.ps1

# 4. pip güncelleyip bağımlılıkları kurun
python -m pip install --upgrade pip
pip install -r requirements.txt
```

> **Not:** `wmi` ve `pywin32` paketleri yalnızca Windows ortamında kurulur; diğer platformlarda `try/except` fallback mekanizması otomatik devreye girer.

---

## Çalıştırma

Sanal ortam aktifken:

```powershell
# Masaüstü uygulaması (pywebview penceresi) olarak başlat
python main.py

# İsteğe bağlı: Yalnızca web sunucusu modunda başlat (http://127.0.0.1:8765)
python main.py --headless
```

---

## API Referansı

| Metot | Uç Nokta | Açıklama |
| :--- | :--- | :--- |
| `WS` | `/ws/metrics` | Saniyelik canlı donanım, AI durumu, yoğun süreçler ve stres testi akışı |
| `GET` | `/api/system/info` | Dinamik algılanan donanım ve işletim sistemi özeti |
| `GET` | `/api/metrics/history` | SQLite WAL'dan zaman serisi metrik geçmişi |
| `GET` | `/api/diagnostics/battery` | `powercfg /batteryreport` sağlık ve döngü analizi |
| `POST` | `/api/diagnostics/audio/test` | Mikrofon RMS / peak dBFS seviye testi |
| `GET` | `/api/diagnostics/camera/check` | Kamera erişimi, çözünürlük ve parlaklık kontrolü |
| `POST` | `/api/cleaner/scan` | Güvenli temizlik kategorilerini silmeden tarar |
| `POST` | `/api/cleaner/clean` | `confirm: true` ile onaylı dosya/kategori temizliği |
| `POST` | `/api/benchmark/run` | CPU / RAM / Disk benchmark çalıştırır ve kaydeder |
| `POST` | `/api/ml/train` | SQLite verileriyle `IsolationForest` modelini eğitir (`models/anomaly_model.pkl`) |
| `GET` | `/api/ml/forecast` | Son 60 sn verisinden 5 dakika sonrası CPU/RAM tahmini |
| `GET` | `/api/ml/root-cause` | Anlık en yoğun 5 süreci (`name`, `pid`, `cpu_percent`, `memory_mb`) döndürür |
| `POST` | `/api/demo/stress-test` | Arayüzü dondurmayan 10 sn kontrollü demo stres testi |
| `GET` | `/api/export-report` | Tek dosyalık karanlık tema HTML sistem raporu indirir |

---

## Güvenlik ve Gizlilik

- Temizlik modülü **hiçbir koşulda kullanıcı onayı olmadan (`confirm: false`) dosya silmez** ve yalnızca tanımlı güvenli kök dizinlerin altındaki dosyalara izin verir.
- Tüm telemetri verileri yerel SQLite (`data/netchronos.db`) dosyasında, AI modeli ise `models/anomaly_model.pkl` dosyasında tutulur; dış sunucuya veri gönderilmez.
- `venv/`, `data/`, `models/`, `__pycache__/`, `*.db` ve `*.pkl` dosyaları `.gitignore` ile hariç tutulmuştur.

---

<p align="center">
  <strong>NetChronos</strong> — Python Full-Stack &amp; System Telemetry Suite
</p>
