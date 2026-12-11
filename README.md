# AI Triage Service

## 1. Ringkasan

Layanan ini menerima webhook insiden pesanan dari aplikasi Laravel (bertanda tangan HMAC), lalu men-triage setiap insiden dengan LLM melalui WFLabs Router: kategori, prioritas, sentimen, ringkasan, dan saran tindakan untuk agen CS. Bila LLM lambat, error, atau jawabannya rusak, fallback rule-based mengambil alih sehingga setiap insiden tetap mendapat hasil triage. Hasilnya tampil di dashboard React. Layanan ini **tidak mengirim pesan apa pun ke pelanggan**.

Dokumen lain: spesifikasi di [`docs/PRD.md`](docs/PRD.md), code review PR Laravel (Bagian C, ditulis kandidat dengan analisis AI sebagai pendukung) di [`REVIEW_NOTES.md`](REVIEW_NOTES.md), kolaborasi dengan AI di [`AI_USAGE.md`](AI_USAGE.md).

## 2. Arsitektur

```
Laravel (OrderStatusController)
   |  POST /api/webhooks/incidents
   |  X-Signature: sha256=<HMAC-SHA256(raw body, WEBHOOK_SECRET)>
   v
+--------------------------- backend: FastAPI (uvicorn :8000) ----------------------------+
| api/webhooks.py                                                                         |
|  1. body > 64 KiB -> 413 (dicek sebelum signature)                                      |
|  2. HMAC salah/hilang -> 401          3. payload tidak valid -> 422 (tanpa echo input)  |
|  4. telepon dinormalisasi ke +62... lalu di-mask (+62812****7890); nomor HP yang        |
|     diketik di `message` disamarkan, lalu `message` dipotong ke 2000 karakter           |
|  5. INSERT idempoten per event_id -> 202 {incident_id, state: received}                 |
|     (event_id yang sama -> 200, tidak diproses ulang)                                   |
|          | diserahkan ke runner setelah respons terkirim                                |
|          v                                                                              |
|  TriageRunner: ThreadPoolExecutor khusus (TRIAGE_WORKERS=4), terpisah dari thread pool  |
|  request. Sweep periodik (tiap 60 s) mengantrekan ulang insiden yang macet `received`.  |
|          |                                                                              |
|          v                                                                              |
|  run_triage: prompt tanpa telepon --> LLMClient --> WFLabs Router /v1/chat/completions  |
|                                       (deadline per attempt, retry terbatas,            |
|                                        circuit breaker)                                 |
|     |-- sukses -> parse_triage (JSON + enum) -> state `triaged`                         |
|     '-- LLM error / timeout / breaker terbuka / output rusak / gagal simpan             |
|            -> rule_based_triage (deterministik) -> state `needs_review`                 |
|          |                                                                              |
|          v  UPDATE bersyarat (state milik agen CS tidak tertimpa), triage_runs + 1      |
+-----------------------------------------|-----------------------------------------------+
                                          v
                               PostgreSQL 16 (service db)
                                          ^
Browser --> frontend: nginx (:8080 host) --/api/*--> backend (:8000)
            React SPA, polling 10 s, panel detail + aksi "Tandai ditangani",
            "Tandai selesai", "Triage ulang" (PATCH/retriage wajib X-Requested-With)
```

Modul utama di `backend/app/`:

| Modul | Isi |
|---|---|
| `main.py` | `create_app()`: engine, `LLMClient`, `TriageRunner`, router, lifespan (`create_all`, sweep saat startup dan periodik; saat berhenti: antrean dibatalkan, triage yang berjalan ditunggu maksimal 8 s, baru LLM client dan engine ditutup) |
| `api/webhooks.py`, `services/signature.py`, `services/incident_ingest.py`, `services/phone.py` | ingest webhook: batas body, HMAC, validasi, masking/redaksi telepon, idempotensi |
| `services/triage_runner.py` | executor triage khusus, pelacakan insiden in-flight, sweep insiden `received` yang macet |
| `services/triage.py` | orchestrator: load -> LLM -> parse -> fallback -> simpan |
| `services/llm_client.py` | satu-satunya akses ke WFLabs (httpx, JSON mode, retry, circuit breaker) |
| `services/triage_prompt.py`, `services/triage_parser.py`, `services/fallback.py` | prompt (redaksi telepon, delimiter anti prompt-injection), parser output AI, aturan fallback |
| `api/incidents.py`, `api/stats.py`, `services/incidents.py`, `services/stats.py` | API dashboard: daftar, detail, transisi state, retriage, statistik |
| `services/csrf.py` | guard CSRF untuk PATCH dan retriage (header `X-Requested-With` + cek `Origin`) |

## 3. Prasyarat

- Docker + Docker Compose v2. Healthcheck memakai `start_interval` (Docker Engine 25+). Diuji dengan Docker 28.1.1 dan Compose v2.35.1.
- Untuk menjalankan tanpa Docker: Python 3.12 (dengan modul `venv`), Node.js 22+ dan npm, `make`.
- Python 3.11+ (library standar saja; diuji dengan 3.12) untuk skrip sampel `python3 scripts/send_sample_webhook.py` di bagian 4.
- Opsional: `curl` dan `openssl` untuk contoh webhook manual di bagian 7.
- Opsional: `LLM_API_KEY` WFLabs. Tanpa key semua fitur tetap jalan; setiap insiden di-triage oleh fallback rule-based.

## 4. Menjalankan dengan Docker

```bash
cp .env.example .env                     # wajib: compose membaca .env (mengisi LLM_API_KEY opsional)
docker compose up --build -d             # sama dengan: make up
python3 scripts/send_sample_webhook.py   # kirim 3 webhook contoh bertanda tangan HMAC
```

Skrip sampel hanya memakai library standar Python 3, jadi jalan di clone baru tanpa `make install`. Secret diambil dari env var `WEBHOOK_SECRET` bila ada, lalu dari Settings backend bila dependency backend terpasang, lalu dari baris `WEBHOOK_SECRET=` di `.env` root repo; nilainya tidak pernah dicetak. Bila sudah menjalankan `make install`, `make sample` melakukan hal yang sama memakai Python dari `.venv`. Target default `http://localhost:8000`; ubah dengan `--url http://localhost:<port>` atau env `SAMPLE_URL`. Backend dan skrip harus memakai secret yang sama; bila berbeda, hasilnya `HTTP 401 {"detail":"invalid signature"}`.

Tanpa `LLM_API_KEY`, ketiga sampel menghasilkan tiga kategori fallback yang berbeda: `delivery_delay`/`high` (pesanan `delayed`, pelanggan marah), `payment_issue`/`high` (pesanan `failed` yang menyebut "transfer"), dan `cancellation`/`medium`.

- Dashboard: http://localhost:8080 (nginx, `/api/` diteruskan ke backend)
- API: http://localhost:8000 (docs: http://localhost:8000/docs)
- Cek cepat: `docker compose ps` (ketiga service `healthy`) dan `curl -s http://localhost:8080/api/stats`.
- `.env.example` langsung jalan apa adanya: `APP_ENV=local` menerima `WEBHOOK_SECRET` placeholder. Tanpa `LLM_API_KEY`, semua insiden di-triage oleh fallback rule-based (`triage_source=fallback`, state `needs_review`, `triage_error` berisi `LLMDisabled`).
- Port host default: Postgres `5433`, backend `8000`, dashboard `8080`. Port sudah dipakai aplikasi lain? Ubah `DB_HOST_PORT`, `BACKEND_PORT`, `FRONTEND_PORT` di `.env`, lalu kirim sampel ke port baru: `python3 scripts/send_sample_webhook.py --url http://localhost:<BACKEND_PORT>` (atau `SAMPLE_URL=http://localhost:<BACKEND_PORT> make sample`). Sampel juga bisa dikirim lewat nginx: `python3 scripts/send_sample_webhook.py --url http://localhost:<FRONTEND_PORT>`. Dashboard di `FRONTEND_PORT` yang tidak tercantum di `CORS_ORIGINS` tetap bisa memakai tombol aksi, karena nginx meneruskan header `Host` lengkap dengan port sehingga guard CSRF mengenalinya sebagai same-origin.
- `make logs` mengikuti log backend; log hanya berisi telepon yang sudah di-mask.
- `docker compose down` (atau `make down`) menghentikan stack; data Postgres tetap di volume `db_data`. `docker compose down -v` juga menghapus volume (data lokal hilang).

Di dalam Docker, `DATABASE_URL` untuk backend dibangun oleh `docker-compose.yml` dari `POSTGRES_*` dan menunjuk ke service `db`; nilai `DATABASE_URL` di `.env` tidak dipakai. Backend berjalan sebagai user non-root (UID 10001). Frontend baru start setelah backend `healthy`.

## 5. Menjalankan tanpa Docker

```bash
make install        # venv + dependency backend & frontend, salin .env bila belum ada
make dev-backend    # http://localhost:8000 (DATABASE_URL default: SQLite backend/triage.db)
make dev-frontend   # http://localhost:5173, proxy /api ke http://localhost:8000
make sample         # di terminal lain: 3 webhook contoh ke http://localhost:8000
```

- Pakai Postgres alih-alih SQLite: `docker compose up -d db`, lalu aktifkan baris `DATABASE_URL=postgresql+psycopg://triage:triage@localhost:5433/triage` di `.env` (ganti `5433` dengan nilai `DB_HOST_PORT` bila sudah diubah).
- Port 8000 sudah terpakai? Jalankan backend di port lain dan arahkan proxy frontend serta skrip sampel ke sana (tiap perintah di terminal sendiri):

  ```bash
  make dev-backend DEV_PORT=8010
  VITE_PROXY_TARGET=http://localhost:8010 make dev-frontend
  SAMPLE_URL=http://localhost:8010 make sample
  ```

- Demo offline tanpa LLM: set `LLM_ENABLED=false` (di `.env` atau sebagai env var saat menjalankan backend).
- Uji koneksi ke WFLabs dengan key di `.env`: `make llm-smoke` (satu panggilan asli memakai prompt dan parser produksi; key tidak dicetak).

## 6. Konfigurasi

Semua variabel ada di `.env.example` dan dibaca lewat `backend/app/config.py` (`Settings`). Nilai env var mengalahkan nilai di `.env`.

| Variabel | Default | Keterangan |
|---|---|---|
| `APP_ENV` | `local` | `local` = mode dev. Nilai lain (mis. `production`) mewajibkan `WEBHOOK_SECRET` acak minimal 32 karakter dan menyembunyikan parameter SQL di log error. |
| `LOG_LEVEL` | `INFO` | Level log untuk logger `app.*`. |
| `POSTGRES_USER` | `triage` | User Postgres (service `db`). |
| `POSTGRES_PASSWORD` | `triage` | Password Postgres. |
| `POSTGRES_DB` | `triage` | Nama database Postgres. |
| `DB_HOST_PORT` | `5433` | Port host untuk Postgres di Docker. |
| `BACKEND_PORT` | `8000` | Port host untuk backend di Docker. |
| `FRONTEND_PORT` | `8080` | Port host untuk dashboard (nginx) di Docker. |
| `DATABASE_URL` | (dikomentari) SQLite `backend/triage.db` | Hanya untuk backend di luar Docker. Contoh Postgres ada di `.env.example`. Di Docker di-set oleh compose. |
| `DB_POOL_SIZE` | `5` | Koneksi tetap per proses backend (Postgres saja). |
| `DB_MAX_OVERFLOW` | `10` | Koneksi tambahan saat beban puncak (Postgres saja). |
| `DB_POOL_TIMEOUT` | `30` | Detik menunggu koneksi bebas sebelum gagal (Postgres saja). |
| `CORS_ORIGINS` | `http://localhost:5173,http://localhost:8080` | Origin yang diizinkan, dipisah koma. Juga dipakai guard CSRF: PATCH/retriage dengan header `Origin` di luar daftar ini (dan bukan same-origin) ditolak 403. |
| `WEBHOOK_SECRET` | `change-me` | Secret HMAC-SHA256 untuk header `X-Signature`. Di luar `local` wajib >= 32 karakter, mis. `python3 -c "import secrets; print(secrets.token_hex(32))"`. |
| `LLM_BASE_URL` | `https://api.wflabs.ai.id/v1` | Base URL WFLabs Router (API kompatibel OpenAI). |
| `LLM_API_KEY` | kosong | Key WFLabs. Kosong = semua insiden lewat fallback. |
| `LLM_MODEL` | `wf/deepseek-v4.1-flash` | Model. Daftar: `GET $LLM_BASE_URL/models`. `wf/auto-free` jalan tetapi lambat: 46–55 s per panggilan, sekali timeout di atas 60 s (PRD §9). |
| `LLM_TIMEOUT_SECONDS` | `30` | Deadline wall-clock per attempt (0 < nilai <= 120). |
| `LLM_MAX_RETRIES` | `1` | Attempt tambahan setelah timeout/5xx/429/error koneksi (0–5). |
| `LLM_MAX_TOKENS` | `600` | Batas token yang dihasilkan; jawaban triage butuh ~200–400. |
| `LLM_ENABLED` | `true` | `false` = lewati LLM, selalu fallback (test, demo offline). |
| `LLM_BREAKER_THRESHOLD` | `3` | Setelah sekian kegagalan LLM berturut-turut, triage langsung memakai fallback... |
| `LLM_BREAKER_COOLDOWN_SECONDS` | `60` | ...selama sekian detik; lalu satu panggilan uji menentukan apakah LLM dipakai lagi. |
| `TRIAGE_WORKERS` | `4` | Thread triage (>= 1): maksimal sekian panggilan LLM bersamaan, sisanya antre. |
| `TRIAGE_SWEEP_INTERVAL_SECONDS` | `60` | Interval sweep yang mengantrekan ulang insiden macet di `received`; `0` mematikan sweep periodik (sweep saat startup tetap jalan). |

Variabel khusus alat dev (tidak ada di `.env.example`): `SAMPLE_URL` (target skrip sampel, default `http://localhost:8000`), `VITE_PROXY_TARGET` (target proxy `/api` untuk `make dev-frontend`, default `http://localhost:8000`), dan `DEV_PORT` (variabel `make` untuk port `make dev-backend`, default `8000`).

## 7. API

Dokumentasi interaktif (OpenAPI): http://localhost:8000/docs.

| Method | Path | Fungsi | Kode respons |
|---|---|---|---|
| GET | `/health` | liveness | 200 |
| POST | `/api/webhooks/incidents` | terima insiden dari Laravel | 202 baru · 200 `event_id` duplikat · 400 `Content-Length` rusak · 401 signature · 413 body > 64 KiB · 422 payload |
| GET | `/api/incidents` | daftar; filter `priority`, `category`, `state`, `triage_source`; `page`, `page_size` (maks 100). Urutan: belum ditriage (`received`) dulu, `resolved` paling akhir, lalu prioritas, lalu terbaru | 200 · 422 filter tidak valid |
| GET | `/api/incidents/{id}` | detail termasuk `raw_payload` (telepon sudah di-mask) | 200 · 404 |
| PATCH | `/api/incidents/{id}` | body `{"state": "acknowledged"}` atau `{"state": "resolved"}`; wajib header `X-Requested-With: XMLHttpRequest` (CSRF) | 200 · 403 CSRF · 404 · 409 transisi tidak diizinkan (mis. dari `received`) · 422 |
| POST | `/api/incidents/{id}/retriage` | jalankan ulang triage (`resolved` ditolak); wajib header `X-Requested-With: XMLHttpRequest` (CSRF) | 202 · 403 CSRF · 404 · 409 |
| GET | `/api/stats` | jumlah per prioritas, kategori, state, sumber triage (semua nilai enum selalu ada, 0 bila kosong) | 200 |

**Guard CSRF (PATCH dan retriage).** Dashboard tidak memakai login, jadi kedua endpoint yang mengubah data dilindungi dua cek (`backend/app/services/csrf.py`, PRD §5 F6):

- Tanpa header `X-Requested-With: XMLHttpRequest` -> `403 {"detail":"missing X-Requested-With header"}`. Halaman di situs lain tidak bisa menambah header custom tanpa preflight CORS, dan preflight hanya lolos untuk `CORS_ORIGINS`.
- Bila header `Origin` dikirim, nilainya harus ada di `CORS_ORIGINS` atau sama dengan host request (same-origin, mis. dashboard di belakang nginx atau proxy Vite); selain itu -> `403 {"detail":"origin not allowed"}`. `Origin: null` ditolak.

Klien tanpa `Origin` (curl, skrip) cukup mengirim header tersebut. Endpoint GET dan webhook (sudah diautentikasi HMAC) tidak terpengaruh.

**Field `triage_runs`.** Respons daftar, detail, PATCH, dan retriage menyertakan `triage_runs`: jumlah penulisan hasil triage yang selesai (LLM atau fallback). Nilainya tetap naik walaupun retriage jatuh ke fallback yang mempertahankan hasil LLM lama, sehingga dashboard bisa tahu kapan triage ulang selesai.

Aturan validasi payload webhook ada di PRD §5 F1: `event_id` 1–64 karakter `[A-Za-z0-9._:-]`, `customer_phone` format Indonesia (`+62…`, `62…`, `0…`), `status`/`previous_status` salah satu dari `pending`, `processing`, `shipped`, `delayed`, `delivered`, `cancelled`, `failed`, `message` <= 2000 karakter, `occurred_at` ISO-8601 dengan zona waktu.

Contoh webhook bertanda tangan (bash, dijalankan dari root repo; ganti `BASE` dengan URL backend):

```bash
BASE=http://localhost:8000
SECRET=$(sed -n 's/^WEBHOOK_SECRET=//p' .env)   # nilai WEBHOOK_SECRET di .env; atau tulis langsung, mis. SECRET=change-me
BODY='{"event_id":"demo-001","source":"laravel-order-service","order_id":12345,"customer_phone":"081234567890","status":"delayed","previous_status":"shipped","message":"Pesanan saya belum sampai sudah 5 hari","occurred_at":"2026-12-11T09:30:00+07:00"}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | sed 's/^.*= //')"
curl -s -w ' HTTP %{http_code}\n' -X POST "$BASE/api/webhooks/incidents" \
  -H 'Content-Type: application/json' -H "X-Signature: $SIG" --data-binary "$BODY"
```

Keluaran (nilai `incident_id` bergantung pada jumlah insiden yang sudah ada, mis. `4` setelah `make sample` di database kosong):

```
{"incident_id":4,"state":"received"} HTTP 202
```

Mengirim body yang sama lagi menghasilkan `{"incident_id":<sama>,"state":"needs_review","duplicate":true} HTTP 200` (state sesuai hasil triage saat itu). Secret yang salah menghasilkan `{"detail":"invalid signature"} HTTP 401`.

Lanjutkan dengan `incident_id` dari respons di atas, yaitu `$BASE/api/incidents/<incident_id dari respons>`:

```bash
ID=4   # ganti dengan incident_id dari respons webhook
curl -s "$BASE/api/incidents/$ID"
curl -s -w ' HTTP %{http_code}\n' -X PATCH "$BASE/api/incidents/$ID" \
  -H 'X-Requested-With: XMLHttpRequest' -H 'Content-Type: application/json' -d '{"state":"acknowledged"}'
curl -s -w ' HTTP %{http_code}\n' -X POST "$BASE/api/incidents/$ID/retriage" \
  -H 'X-Requested-With: XMLHttpRequest'
```

Detail insiden yang baru dibuat ini berisi `customer_phone_masked` dan `raw_payload.customer_phone` `+62812****7890`. PATCH mengembalikan insiden dengan `"state":"acknowledged"` (HTTP 200). `acknowledged` hanya bisa dari `triaged` atau `needs_review`, jadi tunggu sampai triage selesai (beberapa detik dengan LLM); dari `received`, `acknowledged`, atau `resolved` hasilnya 409. Retriage mengembalikan HTTP 202; insiden `acknowledged` tetap `acknowledged` dan `triage_runs` naik satu setelah triage ulang selesai. Tanpa header `X-Requested-With`, kedua perintah terakhir menghasilkan `{"detail":"missing X-Requested-With header"} HTTP 403`.

## 8. Testing

```bash
make test           # seluruh suite pytest, offline (SQLite in-memory + LLM di-mock)
make verify         # ruff lint + test + oxlint + build frontend + validasi docker compose; harus mencetak "verify: OK"
```

Hasil `make test` terakhir: **635 passed**. Test tidak memakai jaringan: database SQLite in-memory per test, LLM lewat `httpx.MockTransport` atau `LLM_ENABLED=false`. Suite bersifat hermetis: `tests/conftest.py` membuang semua variabel Settings dari environment shell dan tidak membaca `.env`, jadi `.env` lokal (termasuk `LLM_API_KEY`) atau mis. `LOG_LEVEL=DEBUG` di shell tidak mengubah hasil.

Tiga file yang menjawab persyaratan Bagian D (225 test) bisa dijalankan terpisah:

```bash
.venv/bin/pytest tests/test_webhook_validation.py tests/test_triage_parser.py tests/test_llm_fallback.py
```

Pemetaan persyaratan Bagian D ke test (nama diverifikasi dengan `.venv/bin/pytest --collect-only -o addopts="" -q`):

| Persyaratan Bagian D | File | Test utama |
|---|---|---|
| Validasi payload webhook (sukses & gagal) | `tests/test_webhook_validation.py` | `test_valid_event_returns_202_with_incident_id_and_received_state`, `test_valid_event_stores_row_with_masked_phone_only`, `test_invalid_field_returns_422_naming_the_field` (52 kasus), `test_missing_signature_header_returns_401`, `test_body_tampered_after_signing_returns_401`, `test_duplicate_event_returns_200_with_existing_incident_and_one_row` |
| Parsing output AI Triage | `tests/test_triage_parser.py` | `test_bare_json_is_parsed`, `test_fenced_json_is_parsed`, `test_enums_are_trimmed_and_lowercased`, `test_confidence_is_clamped_to_unit_interval`, `test_invalid_enum_raises_parse_error` |
| Fallback saat API eksternal gagal | `tests/test_llm_fallback.py` | `test_llm_failure_stores_rule_based_fallback` (12 kasus), `test_llm_timeout_is_retried_then_falls_back`, `test_open_circuit_falls_back_without_calling_the_llm`, `test_llm_disabled_falls_back` |

Test lain: `test_llm_client.py` (retry, deadline, circuit breaker, ukuran respons), `test_fallback_rules.py` (aturan F5), `test_prompt.py` (redaksi telepon, delimiter), `test_redaction.py` (redaksi saat simpan vs di prompt, batas 2000 karakter setelah NFKC), `test_csrf.py` (guard `X-Requested-With` + `Origin`), `test_triage_runs.py` (penghitung `triage_runs`), `test_shutdown.py` (urutan shutdown, tidak menyimpan fallback saat berhenti), `test_scripts.py` (skrip sampel: pembacaan `.env` dengan library standar), `test_triage_orchestrator.py`, `test_incidents_api.py`, `test_stats_api.py`, `test_phone.py`, `test_signature.py`, `test_hardening.py`, `test_config.py`, `test_db.py`, `test_incident_ingest.py`, `test_health.py`.

Kekuatan test dicek dengan mutation testing saat audit QA (T-06): 28 mutan pada kode webhook, parser, fallback, dan API dashboard; semua tertangkap (test menjadi merah), dan kode produksi dipastikan kembali identik setelahnya. Rinciannya di [`AI_USAGE.md`](AI_USAGE.md).

## 9. Keputusan desain & batasan

**Keputusan desain**

- **Webhook tidak menunggu LLM.** Respons 202 dikirim setelah insiden tersimpan; triage berjalan di `TriageRunner` (thread pool khusus) agar panggilan LLM yang lambat tidak menghabiskan thread pool yang melayani request.
- **Fallback selalu ada.** LLM nonaktif atau tanpa key, timeout, 5xx/429, error koneksi, auth, respons rusak atau terlalu besar, circuit breaker terbuka, output yang tidak lolos parser, bahkan kegagalan menyimpan hasil LLM: semuanya berakhir di `rule_based_triage` (deterministik, tanpa jaringan). Urutan aturan (PRD §5 F5): kata pembayaran ("bayar", "transfer", "refund") -> `payment_issue`/`high`; `failed` -> `other`/`high`; `delayed` -> `delivery_delay`/`medium` (`high` bila pelanggan marah); `cancelled` -> `cancellation`/`medium`; lainnya `other`/`low`. Hasil fallback selalu `requires_human=true`, `confidence=0`, state `needs_review`, dan alasannya di `triage_error`. Fallback tidak pernah menimpa hasil LLM sebelumnya (mis. saat retriage gagal).
- **Hasil LLM ditandai untuk manusia** (`requires_human=true`) bila prioritas `critical` atau `confidence` < 0,6.
- **Tidak ada pesan keluar ke pelanggan.** `suggested_action` adalah saran untuk agen CS; notifikasi WhatsApp tetap milik Laravel. Ini mencegah pesan ganda/bertentangan ke nomor yang sama.
- **PII telepon.** `customer_phone` dinormalisasi ke `+62…` lalu hanya bentuk mask yang disimpan, dicatat di log, dan dikembalikan API (`+62812****7890`; minimal 4 digit selalu tersembunyi). Redaksi `message` dibuat dua lapis:
  - **Saat disimpan**, teks dinormalisasi NFKC lalu hanya angka yang berbentuk nomor HP Indonesia (awalan `+62`/`62`/`0` opsional, lalu nomor nasional 9–13 digit yang diawali `8`, boleh dengan pemisah) diganti `[nomor telepon disembunyikan]`. Tanggal, nomor resi, dan nominal tetap terbaca oleh agen CS. Setelah redaksi, `message` dipotong ke 2000 karakter (NFKC bisa memperpanjang teks; redaksi dilakukan dulu agar potongan tidak menyisakan separuh nomor).
  - **Di prompt LLM**, selain itu setiap deret lain >= 8 digit (dengan pemisah) diganti `[angka disamarkan]`, karena model tidak butuh angka itu untuk mengklasifikasi. Teks prompt juga dibatasi 2000 karakter.
  - Respons 422 webhook tidak menggemakan input. Di luar `APP_ENV=local`, parameter SQL disembunyikan di log error.
- **Keamanan webhook.** HMAC-SHA256 atas raw body (`hmac.compare_digest`), dicek sebelum JSON di-parse; body di atas 64 KiB ditolak sebelum dicek signature-nya; karakter kontrol/NUL ditolak 422; `WEBHOOK_SECRET` lemah ditolak saat startup di luar `local`.
- **Keamanan dashboard.** PATCH dan retriage dilindungi guard CSRF (header `X-Requested-With: XMLHttpRequest` wajib, `Origin` harus ada di `CORS_ORIGINS` atau same-origin; detail di bagian 7). Proxy Vite (`changeOrigin: false`) dan nginx (`proxy_set_header Host $http_host`) meneruskan `Host` asli beserta port agar permintaan dari dashboard sendiri dikenali sebagai same-origin. nginx menambah header keamanan (CSP, `X-Frame-Options`, `nosniff`, `Referrer-Policy`), gzip, dan cache aset; rinciannya di `frontend/nginx.conf`.
- **Shutdown bertahap.** Saat backend berhenti, triage yang masih antre dibatalkan dan triage yang sedang berjalan ditunggu maksimal 8 s; baru setelah itu LLM client dan engine database ditutup. Fallback yang muncul karena proses sedang berhenti tidak disimpan: insiden tetap `received` dan diambil sweep di proses berikutnya.
- **Prompt.** Prompt menyebut semua nilai enum yang sah (tanpa itu model mengarang kategori), teks pelanggan dibungkus delimiter dan dinyatakan tidak tepercaya; tag delimiter di dalam teks dinetralkan.
- **Status kontrak WFLabs (PRD §9): terkonfirmasi** dengan key asli pada 2026-12-11. API kompatibel OpenAI: `POST {LLM_BASE_URL}/chat/completions`, `Authorization: Bearer <key>`, `response_format: {"type": "json_object"}` didukung, teks di `choices[0].message.content`. Default `wf/deepseek-v4.1-flash` (~3–4 s per triage; `make llm-smoke` terakhir: 2,9 s). `wf/auto-free` butuh 46–55 s per panggilan dan sekali timeout di atas 60 s, sehingga tidak dijadikan default.

**Batasan yang diketahui**

- Target webhook p95 < 300 ms (PRD §7) belum diukur di bawah beban; yang diuji hanya bahwa webhook tetap cepat (< 1 s) saat banyak triage lambat sedang berjalan.
- Antrean triage ada di memori. Pekerjaan yang hilang saat restart dipulihkan oleh sweep periodik (insiden `received` yang lebih tua dari 2x anggaran waktu LLM: 170 s dengan default). Tidak ada lease di database, jadi beberapa replika backend bisa men-triage insiden yang sama dua kali; desain ini mengasumsikan satu replika.
- Dashboard dan API dashboard tanpa autentikasi (diasumsikan hanya jaringan internal).
- Skema dibuat dengan `Base.metadata.create_all` saat startup, bukan migrasi (Alembic adalah pekerjaan lanjutan); perubahan kolom butuh database baru (`docker compose down -v`, menghapus data).
- Urutan fallback memeriksa kata pembayaran lebih dulu, sehingga insiden `delayed` yang menyebut "refund" diklasifikasikan `payment_issue` (bukan `delivery_delay`) bila LLM tidak tersedia. Sampel `scripts/send_sample_webhook.py` sengaja tidak memakai kata pembayaran pada sampel `delayed` (kata "transfer" ada di sampel `failed`), sehingga demo tanpa key menampilkan `delivery_delay`, `payment_issue`, dan `cancellation`.
- Pola redaksi saat simpan bisa salah sasaran pada kasus tepi: angka 9–13 digit tanpa awalan yang diawali `8`, mis. "Rp 850.000.000", atau tanggal "08/12/2026 10:30", ikut diganti `[nomor telepon disembunyikan]` dan hilang permanen dari `message` yang tersimpan. Sebaliknya, nomor telepon rumah/kantor (mis. `021-…`) tidak berbentuk nomor HP sehingga tetap tersimpan di `message`; nomor itu hanya disembunyikan di prompt LLM (`[angka disamarkan]`).
- Shutdown menunggu triage yang sedang berjalan paling lama 8 s. Retriage insiden `acknowledged` yang masih antre (atau terputus) saat shutdown hilang: sweep hanya mengantrekan ulang insiden `received`, sedangkan insiden `acknowledged` tetap `acknowledged` selama retriage. Hasil lamanya tetap ada; agen CS cukup menekan "Triage ulang" lagi.

## 10. Struktur repo

```
backend/              FastAPI: API & AI orchestration (app/api, app/services, app/models, app/schemas), Dockerfile
frontend/             Dashboard React + Vite; Dockerfile multi-stage + nginx.conf (proxy /api, SPA fallback)
tests/                Automated test pytest (offline, tanpa jaringan)
scripts/              send_sample_webhook.py (make sample), llm_smoke.py (make llm-smoke), task.py (task tracker)
docs/                 PRD.md, TASKS.md, TASK_TRACKER.md, brief.md
.claude/              Subagent (agents/) dan skill (skills/) untuk workflow Claude Code
docker-compose.yml    db (Postgres 16) + backend + frontend, dengan healthcheck
.env.example          Semua variabel konfigurasi beserta komentar
Makefile              Indeks perintah (install, test, verify, up, sample, ...)
README.md · REVIEW_NOTES.md · AI_USAGE.md
```

## 11. Workflow pengembangan dengan agent

Proyek ini dibangun dengan Claude Code dan 6 subagent; alur kerja, prompt, dan bug yang ditemukan ada di [`AI_USAGE.md`](AI_USAGE.md).
