# PRD: AI Triage Service

Status: v1.0, sesuai implementasi akhir (T-11) · Tanggal: 2026-12-11

## 1. Latar belakang

Aplikasi utama perusahaan (Laravel) mengelola status pesanan dan notifikasi WhatsApp ke pelanggan. Tim ingin setiap perubahan status pesanan yang bermasalah (misalnya `delayed`, `failed`) dianalisis otomatis oleh layanan **AI Triage**: diklasifikasikan, diberi prioritas, dirangkum, lalu ditampilkan di dashboard internal agar tim CS bisa menindaklanjuti lebih cepat.

Study case terdiri dari:

| Bagian | Isi | Deliverable |
|---|---|---|
| A | Layanan AI Triage (API + AI orchestration) + dashboard React | `/backend`, `/frontend` |
| C | Code review PR Laravel `OrderStatusController::updateStatus` | `REVIEW_NOTES.md` |
| D | Automated test, Docker, transparansi AI | `/tests`, `Dockerfile`, `docker-compose.yml`, `AI_USAGE.md` |

> **Asumsi:** teks lengkap Bagian A dan B tidak tersedia saat PRD ini ditulis. Kebutuhan Bagian A di bawah diturunkan dari payload PR Laravel (`order_id`, `customer_phone`, `status`) dan checklist pengumpulan. Jika teks Bagian A tersedia, revisi bagian 4–6 lebih dulu.

## 2. Tujuan

1. Menerima event insiden pesanan dari aplikasi Laravel melalui webhook yang aman dan idempoten.
2. Mengklasifikasikan insiden memakai LLM (WFLabs Router) dengan output terstruktur.
3. Tetap berfungsi saat LLM lambat, error, atau mengembalikan output rusak (fallback rule-based).
4. Menyajikan insiden dan hasil triage di dashboard React.
5. Seluruh stack berjalan lokal dengan satu perintah `docker compose up`.

## 3. Non-goals

- **Layanan ini tidak mengirim pesan apa pun ke pelanggan.** Hasil triage hanya berisi saran tindakan untuk agen CS. Notifikasi WhatsApp tetap milik aplikasi Laravel. Keputusan ini menghindari pesan ganda/bertentangan ke nomor pelanggan yang sama.
- Autentikasi pengguna dashboard (cukup jaringan internal untuk study case; dicatat sebagai pekerjaan lanjutan).
- Mengubah kode Laravel.

## 4. Pengguna

| Persona | Kebutuhan |
|---|---|
| Aplikasi Laravel (mesin) | Endpoint webhook yang cepat merespons (< 300 ms), tidak memblokir `updateStatus`. |
| Agen CS | Melihat antrean insiden berdasarkan prioritas, membaca ringkasan AI, menandai selesai. |
| Reviewer study case | Menjalankan stack + test dengan mudah, membaca README/REVIEW_NOTES/AI_USAGE. |

## 5. Kebutuhan fungsional

### F1. Webhook ingest

`POST /api/webhooks/incidents`

Header:
- `X-Signature: sha256=<hex>`: HMAC-SHA256 atas raw body dengan `WEBHOOK_SECRET`.
- `Content-Type: application/json`

Body:

```json
{
  "event_id": "7f1c2e4a-1b2c-4d5e-9f00-123456789abc",
  "source": "laravel-order-service",
  "order_id": 12345,
  "customer_phone": "+6281234567890",
  "status": "delayed",
  "previous_status": "processing",
  "message": "Pesanan saya belum sampai sudah 5 hari",
  "occurred_at": "2026-12-11T09:30:00+07:00"
}
```

Aturan validasi:

| Field | Aturan |
|---|---|
| `event_id` | wajib, string 1–64 karakter `[A-Za-z0-9._:-]`, kunci idempotensi (unik) |
| `source` | wajib, string |
| `order_id` | wajib, integer > 0 atau string non-kosong |
| `customer_phone` | wajib, format nomor Indonesia (`+62…`, `62…`, atau `0…`, tanpa spasi/tanda hubung), dinormalisasi ke `+62…` |
| `status` | wajib, salah satu: `pending`, `processing`, `shipped`, `delayed`, `delivered`, `cancelled`, `failed` |
| `previous_status` | opsional, enum sama |
| `message` | opsional, ≤ 2000 karakter |
| `occurred_at` | wajib, ISO-8601 dengan timezone |

Respons:

| Kondisi | Kode | Body |
|---|---|---|
| Valid, event baru | `202` | `{"incident_id": 1, "state": "received"}` |
| Valid, `event_id` sudah ada | `200` | `{"incident_id", "state", "duplicate": true}`; tidak diproses ulang, kecuali triage-nya hilang (masih `received` melewati batas stale dan tidak sedang diantre) |
| `Content-Length` tidak valid | `400` | `{"detail": "bad content-length"}` |
| Signature salah/hilang | `401` | `{"detail": "invalid signature"}` |
| Body > 64 KiB (dicek sebelum signature) | `413` | `{"detail": "payload too large"}` |
| Payload tidak valid | `422` | detail error per field |

Triage dijalankan **setelah** respons dikirim, di `TriageRunner` (thread pool khusus), sehingga lambatnya LLM tidak menahan pemanggil.

### F2. AI triage

Untuk setiap insiden, orchestrator:

1. Membangun prompt dari `status`, `previous_status`, `message`, `order_id`. **Nomor telepon tidak dikirim ke LLM** (PII); nomor yang diketik pelanggan di `message` disamarkan.
2. Memanggil LLM (F3) dengan timeout dan retry terbatas.
3. Mem-parse output menjadi `TriageResult` (F4).
4. Bila langkah 2 atau 3 gagal: jalankan fallback rule-based (F5).
5. Menyimpan hasil, `triage_source` (`llm` | `fallback`), dan `triage_error` bila ada. Bila insiden sudah punya hasil `llm` (mis. retriage) lalu triage ulang jatuh ke fallback, hasil LLM lama dipertahankan (field, `triaged_at`, state; `received` kembali ke `triaged`) dan hanya `triage_error` yang diisi.

`TriageResult`:

| Field | Tipe | Nilai |
|---|---|---|
| `category` | enum | `delivery_delay`, `payment_issue`, `product_issue`, `cancellation`, `other` |
| `priority` | enum | `low`, `medium`, `high`, `critical` |
| `sentiment` | enum | `negative`, `neutral`, `positive` |
| `summary` | string | ≤ 280 karakter, Bahasa Indonesia |
| `suggested_action` | string | saran tindakan untuk agen CS (bukan pesan ke pelanggan) |
| `requires_human` | bool | `true` bila model menandainya, prioritas `critical`, atau `confidence` < 0,6 |
| `confidence` | float | 0.0–1.0 |

### F3. LLM client (WFLabs Router)

- Base URL: `LLM_BASE_URL` (default `https://api.wflabs.ai.id/v1`), key `LLM_API_KEY`, model `LLM_MODEL`.
- Satu modul (`backend/app/services/llm_client.py`) membungkus HTTP; sisa kode hanya memanggil `complete(messages) -> LLMResponse` (content, model, usage, latency_ms, attempts).
- Selalu kirim `response_format: {"type": "json_object"}` dan `temperature: 0`.
- Timeout `LLM_TIMEOUT_SECONDS` (default 30 s; latensi `wf/deepseek-v4.1-flash` 3,5 s, `wf/auto-free` 46–55 s dan sekali timeout > 60 s, lihat §9), retry `LLM_MAX_RETRIES` (default 1) hanya untuk timeout, error koneksi, 5xx, dan 429.
- Error dipetakan ke `LLMError` (subkelas: `LLMTimeout`, `LLMUnavailable`, `LLMCircuitOpen`, `LLMAuthError`, `LLMBadResponse`, `LLMDisabled`, `LLMClientClosed`).
- `LLM_ENABLED=false` → langsung fallback (dipakai test dan demo offline).
- HTTP transport dapat diinjeksi agar test memakai `httpx.MockTransport`, tanpa jaringan.

### F4. Parser output AI

- Terima teks mentah dari LLM; buang code fence ```` ```json ````; ambil objek JSON pertama.
- Validasi dengan Pydantic; normalisasi enum (huruf kecil, trim).
- `confidence` di luar 0–1 di-clamp; `summary` dipotong ke 280 karakter.
- Output rusak/enum tidak dikenal → `TriageParseError` (memicu fallback, tidak crash).

### F5. Fallback rule-based

Deterministik, tanpa jaringan. Aturan dicek **berurutan dari atas; aturan pertama yang cocok dipakai** (urutan ini menyelesaikan tumpang tindih kata "refund" yang muncul di dua baris):

| Urutan | Kondisi | category | priority |
|---|---|---|---|
| 1 | message mengandung "bayar"/"transfer"/"refund" (status apa pun) | `payment_issue` | `high` |
| 2 | `status = failed` | `other` | `high` |
| 3 | `status = delayed` | `delivery_delay` | `medium` (`high` bila message mengandung kata marah/komplain: "kecewa", "lapor", "parah"; "refund" sudah tertangkap aturan 1) |
| 4 | `status = cancelled` | `cancellation` | `medium` |
| 5 | lainnya | `other` | `low` |

Kata kunci dicocokkan tanpa membedakan huruf besar/kecil, sebagai substring ("pembayaran" cocok dengan "bayar"). `sentiment = negative` bila message mengandung kata marah ("kecewa", "refund", "lapor", "parah"), selain itu `neutral`. Ringkasan dibuat dari status saja (tidak menyalin teks pelanggan).

Hasil fallback selalu `requires_human = true`, `confidence = 0.0`, `state = needs_review`.

### F6. Dashboard API

| Method | Path | Fungsi |
|---|---|---|
| GET | `/health` | liveness |
| GET | `/api/incidents` | daftar, filter `priority`, `category`, `state`, `triage_source`; paginasi `page`, `page_size` (maks 100); urut: belum ditriage (state `received`, termasuk saat triage ulang) dulu, resolved paling akhir, lalu prioritas, lalu terbaru |
| GET | `/api/incidents/{id}` | detail termasuk payload mentah (telepon di-mask) |
| PATCH | `/api/incidents/{id}` | ubah `state` ke `acknowledged` / `resolved` |
| POST | `/api/incidents/{id}/retriage` | jalankan ulang triage |
| GET | `/api/stats` | jumlah per prioritas, kategori, state, sumber triage |

Catatan F6:

- Respons daftar, detail, PATCH, dan retriage menyertakan `triage_runs`: jumlah penulisan hasil triage yang selesai, termasuk fallback yang mempertahankan hasil LLM lama (hanya `triage_error` yang berubah). Dashboard memakainya untuk mengetahui retriage sudah selesai walaupun field yang terlihat tidak berubah.
- Proteksi CSRF: PATCH `/api/incidents/{id}` dan POST `/api/incidents/{id}/retriage` wajib mengirim header `X-Requested-With: XMLHttpRequest`; tanpa header itu → 403 `{"detail": "missing X-Requested-With header"}`. Bila header `Origin` dikirim, nilainya harus ada di `CORS_ORIGINS` atau sama dengan host request (same-origin, mis. lewat proxy nginx); selain itu → 403 `{"detail": "origin not allowed"}`. Endpoint GET dan webhook (sudah diautentikasi HMAC) tidak terpengaruh.

### F7. Dashboard React

- Kartu ringkasan dari `/api/stats`.
- Tabel insiden: badge prioritas berwarna, kategori, ringkasan, sumber (`AI` / `Fallback`), waktu.
- Filter prioritas, kategori, status insiden, dan sumber triage; refresh otomatis tiap 10 detik.
- Panel detail: ringkasan, saran tindakan, confidence, error triage, tombol Tandai ditangani, Tandai selesai, Triage ulang.
- State loading, kosong, dan error ditangani; tetap terbaca di layar 375 px.

## 6. Model data

Tabel `incidents`:

| Kolom | Tipe | Catatan |
|---|---|---|
| `id` | int PK | |
| `event_id` | varchar(64) unique | idempotensi |
| `source` | varchar | |
| `order_id` | varchar | disimpan sebagai string |
| `customer_phone_masked` | varchar | `+62812****7890`; nomor penuh tidak disimpan |
| `status`, `previous_status` | varchar | |
| `message` | text null | nomor berbentuk HP Indonesia (opsional `+62`/`62`/`0`, lalu `8…`, 9–13 digit) yang diketik pelanggan diganti `[nomor telepon disembunyikan]` sebelum disimpan; tanggal, resi, dan nominal tetap. Dipotong ke 2000 karakter setelah normalisasi NFKC. Prompt LLM juga menyamarkan setiap deret ≥ 8 digit lain sebagai `[angka disamarkan]` |
| `occurred_at`, `created_at`, `triaged_at` | timestamptz | |
| `state` | varchar | `received` → `triaged` / `needs_review` → `acknowledged` → `resolved` |
| `category`, `priority`, `sentiment` | varchar null | |
| `summary`, `suggested_action` | text null | |
| `requires_human` | bool | |
| `confidence` | float null | |
| `triage_source` | varchar null | `llm` / `fallback` |
| `triage_error` | text null | |
| `triage_runs` | int not null, default 0 | bertambah 1 tiap penulisan hasil triage yang selesai (LLM atau fallback); triage yang terputus saat shutdown tidak dihitung |
| `raw_payload` | JSON | telepon sudah di-mask, `message` sama dengan kolom `message`, `order_id` string |

Skema dibuat dengan `Base.metadata.create_all` saat startup (cukup untuk study case; Alembic dicatat sebagai lanjutan).

## 7. Kebutuhan non-fungsional

- Webhook p95 < 300 ms (tanpa menunggu LLM).
- Tidak ada secret di repo; `.env.example` lengkap.
- Log terstruktur per insiden (event_id, triage_source, durasi LLM); tanpa nomor telepon penuh.
- Test berjalan offline: SQLite + LLM di-mock.

## 8. Arsitektur

```
Laravel ──(HMAC webhook)──▶ FastAPI /api/webhooks/incidents ──▶ PostgreSQL
                                   │ TriageRunner
                                   ▼
                         Triage orchestrator ──▶ WFLabs LLM
                                   │ gagal/timeout/output rusak
                                   ▼
                           Rule-based fallback
React dashboard (nginx) ──/api──▶ FastAPI ──▶ PostgreSQL
```

Struktur backend:

```
backend/app/
  main.py            create_app (engine, session factory, LLM client, TriageRunner di app.state), router, lifespan (create_all, sweep, shutdown)
  config.py          Settings (env), get_settings
  db.py              make_engine, make_session_factory, init_db, Base, UTCDateTime, get_db / DbSession
  models/            incident.py, enums.py
  schemas/           webhook.py, triage.py, incident.py
  api/               webhooks.py, incidents.py, stats.py
  services/          signature.py, phone.py, incident_ingest.py, incidents.py, stats.py, csrf.py,
                     llm_client.py, triage_prompt.py, triage_parser.py, fallback.py, triage.py,
                     triage_runner.py, log_context.py
```

## 9. Risiko & pertanyaan terbuka

| # | Hal | Status |
|---|---|---|
| 1 | Kontrak API WFLabs: OpenAI-compatible. `POST {LLM_BASE_URL}/chat/completions`, header `Authorization: Bearer <key>`, body `{model, messages, temperature, response_format}`, teks di `choices[0].message.content`, `usage` berisi token. | **Terkonfirmasi** 2026-12-11 (T-00). |
| 2 | Model tersedia (`GET /v1/models`): `wf/deepseek-v4.1-flash`, `wf/deepseek-v4.1-flash-1017`, `wf/agnes-2.5-flash`, `wf/sonnet-4.5`, `wf/gpt-5.6-luna`, `wf/auto-free`, `wf/subq-savant-1.4`. Latensi uji (JSON mode, prompt pendek): `deepseek-v4.1-flash` 3,5 s, `agnes-2.5-flash` 5,0 s, `auto-free` 46–55 s dan sekali timeout > 60 s. | **Terkonfirmasi.** Default `.env.example`: `wf/deepseek-v4.1-flash`. `auto-free` terlalu lambat untuk default. |
| 3 | `response_format: {"type": "json_object"}` didukung dan menghasilkan JSON valid. Tanpanya, `auto-free` timeout. Model mengarang nilai kategori sendiri (`customer_service`, `order_delay`) bila enum tidak disebut. | **Terkonfirmasi.** Selalu kirim `response_format`; prompt wajib menyebut enum; parser F4 tetap menolak enum di luar daftar. |
| 4 | Teks Bagian A/B tidak tersedia. | Revisi PRD bila tersedia. |

## 10. Kriteria selesai (Definition of Done proyek)

Status per 2026-12-11; bukti di `docs/TASK_TRACKER.md`.

- [x] `docker compose up --build` menjalankan db, backend, frontend; dashboard di `http://localhost:8080` (T-08; diulang di T-11 dan pada salinan repo bersih setelah review akhir).
- [x] `make test` hijau, mencakup minimal: validasi webhook (sukses & gagal), parsing output AI, fallback saat API eksternal gagal (635 passed; pemetaan ke test di `README.md` bagian 8).
- [x] `scripts/send_sample_webhook.py` membuat insiden yang tampil di dashboard (T-08, T-11).
- [x] `README.md` dan `AI_USAGE.md` lengkap dan akurat terhadap kode (T-10, T-11).
- [x] `REVIEW_NOTES.md` ditulis kandidat, dengan analisis AI sebagai bahan pendukung (T-12).
- [x] `/submission-check` lolos (T-11).
