# REVIEW NOTES: PR `OrderStatusController::updateStatus`

Reviewer: Muhammad Naufal Hanan

Ditulis oleh kandidat, dengan analisis AI sebagai bahan pendukung (lihat AI_USAGE.md). Kode PR yang ditinjau ada di [`docs/brief.md`](docs/brief.md), bagian C.

## 1. Validasi alur logika & risiko production

> Jika perubahan baru (`$this->aiTriageClient->notifyIncident(...)`) langsung dirilis ke production seperti di atas, risiko teknis apa yang dapat mengganggu fitur utama `updateStatus` (misalnya saat layanan AI Triage sedang lambat atau down)?

- Tidak ada try catch, jika notifyIncident gagal maka semua logika yang ada di dalam method tersebut akan ikut gagal
- Panggilan sinkron di dalam request. notifyIncident dipanggil langsung tanpa timeout. Kalau AI lambat, updateStatus ikut lambat, worker PHP-FPM habis, dan endpoint lain ikut macet. 
- Dipanggil di setiap update status, bukan hanya saat status bermasalah. Hasilnya beban dan boros di layanan AI.
- Tidak ada transaksi dan tidak ada idempotency key. Akibatnya ada race antar request dan duplikasi.
- Bug yang sudah ada: "Halo{$order->customer_name}" tidak punya spasi setelah "Halo".

## 2. Dampak regresi & pengalaman pelanggan

> Potensi konflik atau regresi apa yang dapat terjadi pada sistem notifikasi WhatsApp existing apabila layanan AI Triage juga memicu balasan otomatis ke nomor pelanggan yang sama?

- Pesan ganda atau saling bertentangan ke nomor yang sama. Contoh: Laravel menulis "pesanan terlambat", sementara AI menulis hal lain.
- Urutan pesan tidak pasti. Balasan AI bisa sampai lebih dulu daripada notifikasi resmi.
- Retry bisa mengirim pesan berulang. Pelanggan merasa di-spam, ada risiko dilaporkan, kena rate limit, sampai nomor pengirim diblokir WhatsApp.

## 3. Checklist validasi pre-release

> Tanpa harus menulis kode implementasi penuh, poin pemeriksaan (checklist) dan saran perbaikan arsitektur apa saja yang akan Anda berikan kepada developer Laravel sebelum Pull Request ini disetujui untuk dirilis ke production?

- Pindahkan panggilan ke queued job (afterCommit), dengan timeout, retry, dan backoff. Tambahkan circuit breaker. Kalau AI mati, updateStatus tetap mengembalikan 200.
- Panggil AI hanya pada transisi status yang relevan.
- Validasi input: status dengan Rule::in, ditambah cek otorisasi.
- Gunakan transaksi DB plus outbox atau event after-commit.
- Tambahkan idempotency key, misalnya order_id + status baru + timestamp.
- Lindungi data dan kontrak: masking nomor HP dan payload minimal, signature HMAC, dan contract test terhadap skema webhook.
- Tambahkan test dan rencana rilis:
  - test skenario AI mati atau timeout
  - feature flag untuk rollout bertahap
  - metrik dan alert tingkat kegagalan
  - rencana rollback
- Perbaiki bug spasi di sapaan.
