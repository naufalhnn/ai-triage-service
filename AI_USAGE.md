# AI USAGE

Dokumen ini merangkum kolaborasi dengan AI selama pengembangan. Setiap klaim bersumber dari [`docs/TASK_TRACKER.md`](docs/TASK_TRACKER.md) (waktu, hasil, dan catatan per task) atau kode. Repo ini belum memiliki commit git, jadi riwayat git tidak bisa dijadikan sumber.

## 1. AI Coding Assistant yang digunakan

**Claude Code** dengan model **Claude Opus 5.5**, dipakai sebagai orkestrator (sesi utama) yang membagi pekerjaan ke 6 subagent spesialis di `.claude/agents/`:

| Subagent | Peran | Task |
|---|---|---|
| `backend-engineer` | FastAPI: model DB, webhook, LLM client, parser/fallback/orchestrator, API dashboard; test-first | T-00 (bersama user), T-01–T-05 |
| `frontend-engineer` | Dashboard React + Vite | T-07 |
| `qa-engineer` | Audit test terhadap Bagian D, mutation testing | T-06 |
| `devops-engineer` | Dockerfile, docker-compose, nginx, `.env.example`, skrip sampel | T-08 |
| `release-reviewer` | Menyusun analisis awal PR Laravel (Bagian C) sebagai bahan pendukung kandidat, dan me-review diff setiap task | T-09, review T-01–T-04, review akhir backend (T-11) |
| `docs-writer` | `README.md` dan `AI_USAGE.md` | T-10 |

**`REVIEW_NOTES.md` (Bagian C) ditulis oleh kandidat.** Analisis awal dari agent `release-reviewer` (T-09) dipakai sebagai bahan pendukung saat kandidat me-review PR. Teks final, tingkat keparahan, dan rekomendasi ditentukan kandidat, jadi review ini tidak sepenuhnya dihasilkan AI.

Cara kerjanya:

- **`/build-task T-xx`** (`.claude/skills/build-task/SKILL.md`): sesi utama membaca task di `docs/TASKS.md`, mengirim brief ke agent pemilik, menjalankan `make verify` sendiri, mengirim diff ke `release-reviewer`, mengembalikan temuan blocker/major ke agent pemilik sampai hijau, lalu mencatat hasilnya di tracker.
- **`/submission-check`**: audit akhir terhadap checklist pengumpulan di `docs/brief.md`.
- **Task tracker**: `scripts/task.py` (`make task-start|task-done|task-note`) mencatat waktu mulai/selesai dan catatan per task ke `docs/TASK_TRACKER.md`. Beberapa task berjalan paralel, misalnya T-09 bersamaan dengan T-01, dan T-07 (frontend, memakai mock sementara) bersamaan dengan backend.
- **Gerbang kualitas**: task baru dianggap selesai bila `make verify` (lint + test + lint/build frontend + `docker compose config`) mencetak `verify: OK`.

**LLM runtime berbeda dari AI coding assistant.** Saat aplikasi berjalan, triage insiden memakai **WFLabs Router** (`https://api.wflabs.ai.id/v1`, API kompatibel OpenAI, default `wf/deepseek-v4.1-flash`), dipanggil hanya dari `backend/app/services/llm_client.py`. Claude Code dipakai untuk menulis kode dan dokumen; WFLabs dipakai oleh layanan yang sudah jadi.

**Peran manusia (user)**: menulis `REVIEW_NOTES.md` (Bagian C) dengan analisis AI sebagai bahan pendukung, memberi brief study case, memilih WFLabs sebagai provider (mengoreksi rencana awal AI, lihat bug #1), mengisi `LLM_API_KEY` di `.env`, mengarahkan urutan kerja, dan meminta putaran review akhir dari sudut pandang reviewer setelah submission-check (T-11, lihat bagian 4.7). Log tidak mencatat kode yang diketik manual oleh user. Judul baris log "Issues found & fixed by hand" adalah format log; isinya adalah bug di output AI yang ditemukan lewat review, test, atau uji manual, lalu diperbaiki oleh agent atas arahan sesi utama. Bagian 4 merinci siapa yang menemukan setiap bug.

## 2. Contoh prompt utama

Alurnya: user meminta AI menyiapkan dokumen dan workflow agent, memecah pekerjaan menjadi task, lalu mengerjakan semuanya sampai selesai, diikuti putaran review. Brief untuk tiap subagent ditulis oleh sesi utama dari prompt-prompt ini. Dirangkum dari pesan asli user (Bahasa Indonesia):

1. **Setup dokumen dan workflow agent.** "Setupkan semuanya termasuk instalasi, dokumen PRD, agents, dan semua yang terkait untuk workflow agent, dengan brief seperti ini: [teks brief Bagian C/D dan checklist pengumpulan]." Disusul koreksi: "Saya tidak pakai API dari Claude untuk AI dalam app, saya pakai API dari https://api.wflabs.ai.id/." Hasil: `docs/PRD.md`, 6 subagent di `.claude/agents/`, skill `/build-task` dan `/submission-check`, `Makefile`, struktur repo.
2. **Breakdown task dan tracker.** "Buatkan dokumen untuk mencatat semua task dari awal sampai selesai disertai task tracker-nya; setiap mulai dan selesai, tracker otomatis diperbarui." Hasil: `docs/TASKS.md` (S-01, T-00 sampai T-11), `scripts/task.py`, `docs/TASK_TRACKER.md`.
3. **Kerjakan semua task.** "Kerjakan dari awal sampai selesai sekaligus, berhenti kalau ada yang perlu saya siapkan." Hasil: seluruh task dikerjakan lewat `/build-task`, masing-masing ditutup dengan `make verify`.
4. **Review ulang.** "Pakai mode reviewer dan review sekali lagi untuk memastikan berjalan sempurna tanpa bug." Hasil: tiga review paralel (bagian 4.7).

## 3. Kode yang dihasilkan AI

Keterangan tingkat: **AI penuh** = dihasilkan AI dan diterima tanpa revisi berarti; **AI lalu direvisi** = dihasilkan AI, lalu diubah (juga oleh AI, atas arahan sesi utama) setelah temuan review, QA, atau uji manual; **manual** = ditulis oleh manusia.

| Area | File | Tingkat |
|---|---|---|
| Scaffold & workflow agent | `CLAUDE.md`, `.claude/agents/*`, `.claude/skills/*`, `Makefile`, `scripts/task.py`, `pytest.ini`, `ruff.toml` | AI penuh (S-01), lalu diperluas di task berikutnya (mis. target `make` baru) |
| Spesifikasi | `docs/PRD.md`, `docs/TASKS.md` | AI lalu direvisi: PRD §9 setelah probe API asli (T-00), urutan aturan F5 (T-04), urutan daftar F6 (follow-up T-05) |
| Database | `backend/app/db.py`, `models/incident.py`, `models/enums.py` | AI lalu direvisi (review T-01: panjang kolom, sesi DB) |
| Webhook ingest | `api/webhooks.py`, `schemas/webhook.py`, `services/{signature,phone,incident_ingest}.py` | AI lalu direvisi (review T-02; redaksi telepon di `message` pada follow-up T-06) |
| LLM client | `services/llm_client.py`, `scripts/llm_smoke.py` | AI lalu direvisi (review T-03: deadline total, circuit breaker, `max_tokens`, client bersama) |
| Parser, fallback, prompt, orchestrator, runner | `schemas/triage.py`, `services/{triage_parser,fallback,triage_prompt,triage,triage_runner,log_context}.py` | AI lalu direvisi (review T-04: 1 blocker + 5 major) |
| API dashboard | `api/incidents.py`, `api/stats.py`, `schemas/incident.py`, `services/{incidents,stats}.py` | AI lalu direvisi (urutan `resolved`, urutan retriage, duplikat saat triage ulang) |
| Frontend | `frontend/src/*` (`api.js`, `useApi.js`, `App.jsx`, `components/*`, `index.css`), `frontend/vite.config.js` | AI lalu direvisi (integrasi dengan API asli, T-07; review akhir: deteksi selesai retriage lewat `triage_runs`, clamp halaman, header `X-Requested-With`, aksesibilitas modal) |
| Docker | `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml`, `.env.example`, `scripts/send_sample_webhook.py` | AI lalu direvisi (healthcheck dan resolver nginx, T-08; review akhir: header keamanan, gzip, cache, `Host $http_host` di nginx; skrip sampel membaca `.env` dengan library standar dan sampel diganti) |
| Perbaikan review akhir backend | `services/csrf.py` (baru), `models/incident.py` (`triage_runs`), `services/{triage,triage_runner,llm_client,phone,incident_ingest,triage_prompt,incidents}.py`, `main.py`, `api/{incidents,webhooks}.py`, `config.py`, `Makefile` (`DEV_PORT`) | AI lalu direvisi (temuan review akhir oleh agent, bagian 4.7) |
| Test | `tests/*` (635 test) | AI: ditulis test-first oleh `backend-engineer`, diaudit dan ditambah 38 test oleh `qa-engineer`; dua test race ditulis ulang setelah mutation testing; review akhir menambah 77 test (557 -> 634: `test_triage_runs.py`, `test_csrf.py`, `test_shutdown.py`, `test_redaction.py`, `test_scripts.py`, plus tambahan di file lama) dan membuat `conftest.py` hermetis; perbaikan dari audit antislop menambah 1 test (634 -> 635, bug #41) |
| Dokumen dinilai | `README.md`, `AI_USAGE.md` (T-10) | AI lalu direvisi (5 pernyataan tidak akurat dikoreksi; disinkronkan dengan perbaikan review akhir) |
| Code review Bagian C | `REVIEW_NOTES.md` | ditulis kandidat; analisis AI (T-09) sebagai bahan pendukung |
| Konfigurasi rahasia | `.env` (`LLM_API_KEY`) | manual (user) |

Ringkasnya, hampir seluruh kode dan dokumen dihasilkan AI, kecuali `REVIEW_NOTES.md`, yang ditulis kandidat dengan analisis AI sebagai bahan pendukung. Kontribusi manusia ada pada arahan, keputusan (provider WFLabs, key), dan gerbang review. Gerbang itu dijalankan oleh agent `release-reviewer` dan `qa-engineer` serta pemeriksaan sesi utama (`make verify`, uji live, screenshot), bukan oleh manusia yang membaca setiap baris.

## 4. Bug & kekurangan kode AI yang ditemukan dan diperbaiki

Dikelompokkan menurut siapa yang menemukannya. Perbaikan perilaku di backend dikerjakan test-first (test merah dulu, lalu kode). Frontend dan konfigurasi nginx/Docker tidak punya test otomatis; perbaikannya diverifikasi dengan playwright, `curl`, dan uji manual (bagian 5).

### 4.1 Ditemukan oleh user

| # | Bug / kekurangan | Gejala | Cara ditemukan | Perbaikan |
|---|---|---|---|---|
| 1 | Rencana awal AI memakai Anthropic SDK sebagai provider LLM | Provider tidak sesuai dengan yang dipakai user | User mengoreksi saat setup ("aku pakai API dari https://api.wflabs.ai.id/") | LLM client dibuat netral provider memakai `httpx`; kontrak WFLabs dicatat sebagai asumsi lalu dikonfirmasi di T-00 |

### 4.2 Ditemukan lewat uji API WFLabs asli (T-00, dengan key dari user)

| # | Bug / kekurangan | Gejala | Cara ditemukan | Perbaikan |
|---|---|---|---|---|
| 2 | Timeout default 15 s dari setup terlalu pendek untuk `wf/auto-free` (46–55 s, sekali timeout di atas 60 s) | Setiap panggilan akan timeout dan diam-diam jatuh ke fallback | Probe `curl` ke `/chat/completions` dengan key asli | Default model `wf/deepseek-v4.1-flash` (3,5 s), timeout dinaikkan ke 30 s |
| 3 | Prompt tanpa daftar enum | Model mengarang kategori sendiri (`customer_service`, `order_delay`) | Probe yang sama | Prompt wajib menyebut semua nilai enum; parser tetap menolak nilai di luar daftar |

### 4.3 Ditemukan oleh agent review (`release-reviewer`), terlewat oleh implementasi pertama

| # | Bug / kekurangan | Gejala | Cara ditemukan | Perbaikan |
|---|---|---|---|---|
| 4 | Kolom `source`/`order_id` `String(255)` tanpa batas di skema request | Nilai > 255 karakter menjadi `DataError` (HTTP 500) di Postgres, tetapi lolos di SQLite sehingga test tidak menangkapnya | Review T-01 | Model mengekspor konstanta panjang maksimum yang dipakai skema webhook sebagai `max_length` (422) |
| 5 | Sesi DB request ditahan selama background task (FastAPI 0.167, `Depends` biasa) | Sesi tertahan selama panggilan LLM 30–60 s, pool koneksi bisa habis | Review T-01 | `DbSession` dengan `Depends(get_db, scope="function")`; test membuktikan sesi ditutup sebelum background task jalan |
| 6 | Body webhook dibaca utuh sebelum HMAC tanpa batas | POST 400 MB tanpa signature membuat RSS proses 855 MB | Review T-02 | 413 untuk body > 64 KiB (dari `Content-Length` dan saat streaming), sebelum cek signature |
| 7 | Triage berjalan di `BackgroundTasks` (thread pool AnyIO bersama, 40 slot) | Saat banyak panggilan LLM lambat, p95 webhook naik ke 8,3 s | Review T-02 | `TriageRunner`: `ThreadPoolExecutor` khusus (`TRIAGE_WORKERS=4`); test membuktikan webhook < 1 s saat triage lambat berjalan |
| 8 | NUL/karakter kontrol lolos validasi | Postgres `DataError` -> HTTP 500, pengirim mengulang terus | Review T-02 | 422; `event_id` dibatasi `[A-Za-z0-9._:-]{1,64}` |
| 9 | Insiden macet di `received` setelah restart | Antrean di memori hilang saat proses berhenti | Review T-02 dan T-04 | Sweep saat startup, lalu sweep periodik (`TRIAGE_SWEEP_INTERVAL_SECONDS=60`) |
| 10 | Read timeout httpx berlaku per read, bukan total | Server yang mengirim 1 byte/detik membuat panggilan 2 s bertahan 8 s | Review T-03 (probe socket) | Body di-stream dengan deadline wall-clock per attempt dan batas 256 KB |
| 11 | Tidak ada circuit breaker | Saat WFLabs down, setiap triage menunggu ~61 s sebelum fallback; 200 insiden ~50 menit | Review T-03 | Circuit breaker thread-safe (3 kegagalan berturut-turut, cooldown 60 s, satu probe half-open) |
| 12 | **Blocker**: gagal menyimpan hasil setelah LLM sukses | NUL atau lone surrogate di output LLM membuat penyimpanan gagal; insiden macet di `received` selamanya | Review T-04 (skrip probe) | Simpan dicoba ulang sekali, lalu hasil fallback ditulis dengan `triage_error="StoreError: <type>"`; sisa kasus dipulihkan sweep. Output LLM dibersihkan dari karakter kontrol dan surrogate |
| 13 | Redaksi telepon di prompt bolong | Format `(0812) 3456-7890`, `+62 (812) ...`, pemisah ` - ` dan `/`, en dash, spasi ganda, digit fullwidth lolos ke LLM; tag `< /customer_message>` lolos penetralan | Review T-04 | NFKC lalu setiap deret >= 8 digit dengan <= 3 pemisah disamarkan; regex tag lebih longgar |
| 14 | Retriage yang jatuh ke fallback menimpa hasil LLM sebelumnya yang valid | Hasil AI yang baik hilang karena gangguan sesaat | Review T-04 | Fallback mempertahankan hasil LLM lama dan hanya mengisi `triage_error` (PRD §5 F2) |
| 15 | Test tautologis | Test mengecek konstanta atau mengulang hierarki kelas, bukan perilaku | Review T-03 dan T-04 | Diganti test perilaku |

Review T-02 juga menemukan 8 temuan minor (mis. mask menampilkan 7 dari 8 digit nomor pendek, log `app.*` tidak pernah muncul di uvicorn, parameter SQL berisi pesan pelanggan di traceback, service mau start dengan `WEBHOOK_SECRET=change-me` di production). Semuanya diperbaiki; daftar lengkap ada di log T-02.

### 4.4 Ditemukan oleh agent QA (`qa-engineer`, T-06) lewat mutation testing dan audit

| # | Bug / kekurangan | Gejala | Cara ditemukan | Perbaikan |
|---|---|---|---|---|
| 16 | Dua test race buatan agent lolos walau guard race dihapus | Mutan D1/D2 (guard `UPDATE` bersyarat dihapus) tidak tertangkap: identity map SQLAlchemy memegang instance secara lemah, jadi instance "basi" di test sudah di-garbage-collect dan service membaca ulang baris segar | Mutation testing | Test memegang instance selama pemanggilan dan memastikan instance itu yang dipakai service |
| 17 | Mutan "biarkan `LLMTimeout` lolos" tidak terdeteksi | `except Exception` di orchestrator tetap jatuh ke fallback; bedanya hanya level log | Mutation testing | Test baru: kegagalan LLM yang wajar tidak dicatat sebagai error tak terduga |
| 18 | Nomor telepon yang diketik pelanggan di `message` tersimpan utuh | Melanggar aturan PII di `CLAUDE.md`: nomor hanya disamarkan di prompt LLM, tetapi tetap tersimpan dan dikembalikan API | Audit QA (tidak tertangkap oleh code review sebelumnya) | `redact_phone_numbers` di `services/phone.py` dipakai sebelum simpan dan di prompt; diperbaiki sesi utama |
| 19 | Webhook duplikat untuk insiden lama yang sedang ditriage ulang mengantrekan triage tambahan | Panggilan LLM ganda | Audit QA | Insiden yang sedang antre/berjalan di proses ini dilewati; diperbaiki sesi utama |
| 20 | Insiden yang sedang ditriage ulang diurutkan memakai prioritas lamanya | Tidak dikelompokkan bersama insiden yang belum ditriage | Audit QA | `state=received` selalu dianggap belum ditriage saat mengurutkan; diperbaiki sesi utama |

### 4.5 Ditemukan oleh sesi utama (orkestrator)

| # | Bug / kekurangan | Gejala | Cara ditemukan | Perbaikan |
|---|---|---|---|---|
| 21 | Insiden `resolved` berprioritas `critical` muncul di atas pekerjaan yang masih terbuka | Antrean CS menampilkan pekerjaan selesai di posisi teratas | Review visual screenshot dashboard terhadap API asli; tidak tertangkap test | Aturan "resolved paling akhir" + test `test_list_sort_puts_resolved_incidents_after_open_ones`; PRD §5 F6 diperbarui |

### 4.6 Ditemukan oleh agent pelaksana saat menguji kodenya sendiri

| # | Bug / kekurangan | Gejala | Cara ditemukan | Perbaikan |
|---|---|---|---|---|
| 22 | SQLite membuang timezone pada `DateTime(timezone=True)` | Timestamp API tanpa offset | Test `test_timestamps_read_back_timezone_aware_in_utc` (T-01) | TypeDecorator `UTCDateTime` |
| 23 | Body 422 bawaan Pydantic menggemakan input | Nomor telepon lengkap dikembalikan di respons error | Test `test_422_response_does_not_echo_input_values` (T-02) | Error dibangun tanpa `input`/`context` |
| 24 | Tombol aksi dashboard aktif untuk transisi yang ditolak backend | Klik Tandai ditangani/Tandai selesai pada insiden `received`, atau Triage ulang pada `resolved`, berujung 409 | Pekerjaan `frontend-engineer` di T-07, saat integrasi dengan API asli dan verifikasi playwright (log tidak merinci cara penemuannya) | Aturan tombol mengikuti backend, ada baris petunjuk; 409 dari race ditampilkan apa adanya dan panel di-refresh |
| 25 | Panel detail menyembunyikan hasil sebelumnya saat retriage | Hasil lama tampil "belum tersedia" | Uji yang sama (T-07) | Hasil lama ditampilkan dengan tanda usang; panel refresh tiap 2,5 s sampai `triaged_at` berubah |
| 26 | nginx me-resolve `backend` sekali saat start | Setelah container backend dibuat ulang (IP baru), dashboard mendapat 502 sampai nginx di-restart | Pekerjaan `devops-engineer` di T-08 (log tidak merinci cara penemuannya) | `resolver 127.0.0.11` + variabel di `proxy_pass` |
| 27 | Frontend start sebelum backend siap, tanpa healthcheck | Dashboard bisa tampil sebelum API siap | Pekerjaan T-08 (sama) | `depends_on: backend: service_healthy` + healthcheck frontend |

### 4.7 Ditemukan pada review akhir (T-11, tiga review paralel oleh agent)

Setelah submission-check lolos, user meminta review ulang dari sudut pandang reviewer. Sesi utama menjalankan tiga review paralel, semuanya oleh agent AI (bukan dibaca manual oleh manusia):

| Review | Hasil (dari `docs/TASK_TRACKER.md`) |
|---|---|
| Simulasi clone bersih (reviewer menjalankan README dari nol) | semua perintah README jalan; 3 risiko pengiriman (repo belum di-commit, bagian A/B brief kosong, `AI_USAGE.md` tanpa kontribusi manual) + 8 minor |
| Review frontend | 3 major, 14 minor |
| Review backend menyeluruh (`release-reviewer`) | 0 blocker, 0 major, 13 minor |

Temuan utama dan perbaikannya (perbaikan backend test-first, perbaikan frontend dan nginx dicek ulang dengan playwright dan `curl`):

| # | Bug / kekurangan | Gejala | Cara ditemukan | Perbaikan |
|---|---|---|---|---|
| 28 | Selesainya retriage dideteksi dari perubahan `triaged_at` | Bila retriage jatuh ke fallback yang mempertahankan hasil LLM lama, `triaged_at` tidak berubah sehingga dashboard tidak pernah tahu retriage selesai | Review frontend | Kolom baru `triage_runs` (naik di setiap penulisan hasil, termasuk fallback), dipakai panel detail; batas 60 s agar UI tidak menggantung |
| 29 | Halaman tidak di-clamp setelah jumlah hasil menyusut | Setelah insiden di-resolve dan hasil berkurang, halaman aktif bisa berada di luar akhir data dan tampil kosong | Review frontend | Halaman di-clamp saat render; empty state berdasarkan `total` |
| 30 | Endpoint PATCH dan retriage tanpa proteksi CSRF | Halaman situs lain bisa memicu retriage lintas origin tanpa preflight (dashboard tanpa login) | Review frontend | Header wajib `X-Requested-With: XMLHttpRequest` + cek `Origin` (403), dikirim frontend di setiap non-GET; test PATCH/retriage lama ikut mengirim header |
| 31 | Urutan shutdown salah | LLM client dan engine ditutup saat triage masih berjalan; panggilan yang terputus jatuh ke fallback dan disimpan seolah hasil asli; `close()` membuat client diam-diam membuat pool baru | Review backend (skrip probe sementara `shutdown_probe.py`) | Antrean dibatalkan, triage berjalan ditunggu maksimal 8 s, baru client dan engine ditutup; `LLMClientClosed` setelah close; fallback saat berhenti tidak disimpan (baris tetap `received` untuk sweep) |
| 32 | Suite test tidak hermetis | `LOG_LEVEL=DEBUG` di shell membuat satu test gagal; `.env` repo membocorkan setelan LLM ke test | Review backend | `conftest.py` membuang semua variabel Settings dari environment, mem-pin sisanya, dan tidak membaca file env |
| 33 | Test bergantung pada waktu nyata | Test restart memakai ambang stale 1 s terhadap waktu berjalan, dan batas latensi 1 s | Review backend | Jam yang diinjeksi untuk cutoff sweep; batas latensi 3 s |
| 34 | Ekspansi NFKC melewati batas 2000 karakter | U+FDFA x 2000 menjadi 36.000 karakter tersimpan | Review backend | Potong setelah redaksi (redaksi dulu agar potongan tidak menyisakan separuh nomor); batas yang sama di prompt |
| 35 | Redaksi berlebihan tersimpan permanen | Ingest mengganti setiap deret >= 8 digit, sehingga tanggal dan nomor resi hilang selamanya dari `message` | Review backend | Pola nomor HP Indonesia saat simpan; pola lebar tetap di prompt dengan placeholder netral `[angka disamarkan]` |
| 36 | Retriage insiden `acknowledged` tidak menulis apa pun | Pembacaan basi memungkinkan insiden yang sudah `resolved` ditriage ulang | Review backend | Satu `UPDATE` bersyarat (`state != resolved`) + cek ulang setelah reload; test race deterministik lewat hook `do_orm_execute` |
| 37 | Webhook duplikat selalu mencoba `INSERT` | Log ERROR unique-violation di Postgres untuk setiap pengiriman ulang | Review backend (skrip probe sementara `pg_exercise.py`) | Cari per `event_id` dulu; diverifikasi di Postgres 16 sementara: duplikat berurutan 0 ERROR (satu tersisa untuk burst 6 thread bersamaan, jalur `IntegrityError` sengaja dipertahankan) |
| 38 | Inkonsistensi kecil | `raw_payload.order_id` tetap int padahal kolom dan API string; webhook membaca secret dari cache global `get_settings()`, bukan setelan app; `app.main` mengekspor ulang helper runner | Review backend | Diperbaiki sesuai daftar |
| 39 | Pengalaman clone bersih | `python3 scripts/send_sample_webhook.py` berhenti dengan "run make install"; sampel 1 mengandung "refund" sehingga demo tanpa key menampilkan `payment_issue` alih-alih `delivery_delay`; port dev di-hard-code | Simulasi clone bersih | Fallback baca `.env` dengan library standar (secret tidak dicetak); kata pembayaran dipindah ke sampel `failed`; `DEV_PORT ?= 8000` |
| 40 | Guard CSRF baru menolak dashboard sendiri | Setiap PATCH/POST lewat proxy Vite mendapat 403 "origin not allowed" karena shorthand proxy Vite mengaktifkan `changeOrigin` (Host berubah, Origin tidak); nginx memakai `$host` yang membuang port, sehingga `FRONTEND_PORT` non-default yang tidak ada di `CORS_ORIGINS` juga ditolak | Agent pelaksana frontend saat cek ulang dengan playwright terhadap backend asli (bug integrasi yang muncul dari perbaikan #30) | `changeOrigin: false` di `vite.config.js`; nginx meneruskan `Host $http_host` |

Yang dicatat tetapi sengaja tidak diubah: retriage insiden `acknowledged` yang masih antre hilang saat restart (sweep hanya mengambil `received`), dan kasus tepi pola redaksi saat simpan (angka 9–13 digit diawali `8` tanpa awalan, tanggal "08/12/2026 10:30", telepon rumah tetap tersimpan). Keduanya tercantum di batasan [`README.md`](README.md) bagian 9.

Kekurangan yang diketahui tetapi belum diperbaiki (mis. p95 belum diukur di bawah beban, antrean di memori tanpa lease multi-replika, dashboard tanpa autentikasi) tercantum di [`README.md`](README.md) bagian 9.

### 4.8 Ditemukan saat merapikan komentar kode (setelah T-11)

Agent yang memeriksa komentar kode menemukan komentar yang bertentangan dengan kodenya; ternyata kodenya yang salah.

| # | Bug / kekurangan | Gejala | Cara ditemukan | Perbaikan |
|---|---|---|---|---|
| 41 | Pesan exception tak dikenal disimpan di `triage_error` | Pesan lengkap exception yang tidak dikenal (sampai 500 karakter, bisa berisi PII) tersimpan di `triage_error` dan tampil di dashboard, padahal komentar di atasnya menyebut pesan itu harus dibatasi | Agent audit komentar kode melihat komentar bertentangan dengan kode | Diperbaiki sesi utama secara test-first: hanya nama tipe exception yang disimpan; test `test_unexpected_exception_message_is_not_stored_or_shown` |

## 5. Validasi

Output AI tidak diterima hanya karena terlihat benar. Lapisan validasinya:

1. **Test otomatis, test-first di backend.** Setiap perilaku backend baru mendapat test di `tests/` sebelum kodenya ditulis. Suite akhir: 635 test, offline (SQLite in-memory, LLM lewat `httpx.MockTransport`) dan hermetis terhadap shell maupun `.env` (sebelum review akhir: 557 test). Setiap task harus lolos `make verify` (`verify: OK`).
2. **Agent review per task.** `release-reviewer` me-review diff T-01 sampai T-04 sebelum task ditutup: T-01 2 major, T-02 3 major + 8 minor, T-03+T-04 1 blocker + 5 major + 13 minor (angka dari tracker). Semua blocker dan major dikembalikan ke agent pemilik dan diperbaiki test-first. Reviewer juga memakai skrip probe (mis. socket yang mengirim 1 byte/detik, POST 400 MB sambil mengukur RSS).
3. **Mutation testing** (T-06). `qa-engineer` merusak kode produksi satu per satu (28 mutan pada webhook, parser, fallback, API dashboard) dan memastikan test menjadi merah. Dua mutan awalnya lolos (bug #16) dan dua lainnya tertutup oleh catch-all (bug #17); setelah perbaikan semua 28 tertangkap. Kode produksi di-diff identik dengan snapshot sebelum percobaan.
4. **Panggilan WFLabs asli.** Probe kontrak di T-00; smoke call `make llm-smoke` di T-03 (3,0 s) dan T-04 (prompt dan parser produksi, 3,9 s, hasil `delivery_delay`/`high`/`negative`); uji live T-05 (3 webhook ditriage LLM dalam 3,3–3,9 s); T-08 di Docker (2,6–3,5 s); T-10 (`make llm-smoke`, 2,9 s).
5. **Docker end-to-end** (T-08). Ketiga service `healthy` dalam ~11 s; 6 webhook (langsung dan lewat nginx) ditriage; data bertahan setelah `restart`, `--force-recreate`, dan `down`/`up`; mode tanpa key menghasilkan fallback; log dicek tidak berisi telepon lengkap atau secret; `APP_ENV=production` dengan secret placeholder gagal start tanpa menampilkan nilainya.
6. **Verifikasi visual.** `frontend-engineer` memeriksa dashboard dengan playwright terhadap backend asli: data LLM dan fallback, aksi, race 409, retriage, filter, state loading/kosong/error/backend mati, lebar 375–1440 px. Sesi utama me-review screenshot dan menemukan bug #21.
7. **Dokumen diuji.** Setiap perintah di `README.md` dijalankan di T-10, dan perintah yang berubah dijalankan ulang pada salinan repo bersih setelah review akhir.
8. **Review akhir oleh agent** (T-11, atas permintaan user). Tiga review paralel: simulasi clone bersih, review frontend, review backend menyeluruh (rincian di bagian 4.7). Reviewer backend memakai skrip probe sementara yang tidak disimpan di repo (`shutdown_probe.py`, `pg_exercise.py` pada Postgres 16 sementara); perbaikan frontend dicek ulang dengan playwright terhadap backend asli di port scratch (baris ditriage LLM asli, lalu `LLM_ENABLED=false` untuk retriage) dan konfigurasi nginx di image frontend (`nginx -t`, header respons, halaman dirender di bawah CSP tanpa pelanggaran). Cek ulang inilah yang menemukan bug #40.
