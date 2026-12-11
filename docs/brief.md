# Brief study case (salinan asli)

> Teks Bagian A dan B belum disalin ke sini. Tempelkan bila tersedia, lalu revisi `docs/PRD.md`.

## Bagian C — Code review PR Laravel

Catatan untuk Kandidat (No Coding Required):
Anda tidak perlu membangun server Laravel atau menulis ulang fitur di Laravel. Bagian ini bertujuan mengevaluasi kemampuan Anda dalam membaca alur logika kode existing dan memvalidasi potensi dampak perubahan sebelum dirilis ke production.

Perusahaan memiliki aplikasi utama berbasis Laravel yang menangani status pesanan dan notifikasi pelanggan. Tim developer Laravel mengajukan perubahan kode berikut (Pull Request) untuk menghubungkan aplikasi utama dengan layanan AI Triage yang Anda bangun di Bagian A:

```php
<?php

namespace App\Http\Controllers;

use App\Models\Order;
use App\Services\NotificationService;
use App\Services\AiTriageClient;
use Illuminate\Http\Request;

class OrderStatusController extends Controller
{
    protected $notificationService;
    protected $aiTriageClient;

    public function __construct(NotificationService $notificationService, AiTriageClient $aiTriageClient)
    {
        $this->notificationService = $notificationService;
        $this->aiTriageClient = $aiTriageClient;
    }

    public function updateStatus(Request $request, $orderId)
    {
        $order = Order::findOrFail($orderId);
        $oldStatus = $order->status;

        $order->status = $request->input('status');
        $order->save();


        if ($order->status === 'delayed' && $oldStatus !== 'delayed') {
            $this->notificationService->sendWhatsApp(
                $order->customer_phone,
                "Halo{$order->customer_name}, pesanan #{$order->id} mengalami keterlambatan."
            );
        }


        $this->aiTriageClient->notifyIncident([
            'order_id' => $order->id,
            'customer_phone' => $order->customer_phone,
            'status' => $order->status,
        ]);

        return response()->json([
            'message' => 'Order status updated successfully',
            'data' => $order
        ]);
    }
}
```

Pertanyaan Tinjauan (Tuliskan jawaban Anda di dalam file REVIEW_NOTES.md):

1. **Validasi Alur Logika & Risiko Production:** Jika perubahan baru (`$this->aiTriageClient->notifyIncident(...)`) langsung dirilis ke production seperti di atas, risiko teknis apa yang dapat mengganggu fitur utama `updateStatus` (misalnya saat layanan AI Triage sedang lambat atau down)?
2. **Dampak Regresi & Pengalaman Pelanggan:** Potensi konflik atau regresi apa yang dapat terjadi pada sistem notifikasi WhatsApp existing apabila layanan AI Triage juga memicu balasan otomatis ke nomor pelanggan yang sama?
3. **Checklist Validasi Pre-Release:** Tanpa harus menulis kode implementasi penuh, poin pemeriksaan (checklist) dan saran perbaikan arsitektur apa saja yang akan Anda berikan kepada developer Laravel sebelum Pull Request ini disetujui untuk dirilis ke production?

## Bagian D — Quality Engineering, Docker & AI Workflow

**Automated Testing:** Sertakan minimal 3 automated test (menggunakan Pytest, Jest, atau framework testing lain yang relevan) yang menguji:
- Validasi payload webhook (sukses & gagal).
- Parsing output dari AI Triage.
- Skenario fallback/error handling saat API eksternal gagal.

**Containerization:** Sediakan Dockerfile dan docker-compose.yml sehingga seluruh komponen aplikasi (Backend, Frontend, Database) dapat dijalankan secara lokal dengan mudah.

**Transparansi Penggunaan AI (AI_USAGE.md):** Buat file AI_USAGE.md yang mendokumentasikan:
- AI Coding Assistant apa yang Anda gunakan.
- Contoh prompt utama yang Anda gunakan selama pengembangan.
- Bagian kode atau logika mana yang dihasilkan oleh AI, serta bug atau kekurangan kode AI yang Anda temukan dan perbaiki secara manual.

## 3. Checklist Pengumpulan (Repository Structure)

- `/backend` — Source code layanan API & AI Orchestration
- `/frontend` — Source code dashboard React JS
- `/tests` — Automated test cases
- `docker-compose.yml` & `.env.example` — Konfigurasi environment & container
- `README.md` — Panduan instalasi, arsitektur sistem singkat, dan cara menjalankan test
- `REVIEW_NOTES.md` — Catatan hasil code review & analisis regresi Laravel (Bagian C)
- `AI_USAGE.md` — Dokumentasi kolaborasi dengan AI Coding Assistant (Bagian D)
