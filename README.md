# MIXYY AI Mobile — Screenshot Only

Aplikasi mobile-first berbasis web/PWA. Tidak perlu laptop, MT5 desktop, EA, market-data API, scheduled scanner, atau VPS pribadi. User memakai MT5 Android/iOS untuk screenshot dan dashboard MIXYY di browser HP.

## Yang tersedia
- Upload 1–4 screenshot H4/H1/M15/M5 dari galeri HP.
- Analisis chart melalui OpenRouter vision model.
- Keputusan BUY/SELL/SKIP, entry, SL, TP, RR, risk 10/15/20%, lot.
- Server-side risk validation dan daily loss guard berbasis realized P/L jurnal.
- Jurnal trade, balance, net P/L, win rate.
- Responsive web UI dan manifest untuk Add to Home Screen.

## Batasan penting
- Aplikasi tidak membaca chart/akun Exness secara live dan tidak mengeksekusi order.
- Screenshot harus menunjukkan simbol, timeframe, dan skala harga sejelas mungkin.
- Equity = modal awal + realized P/L yang user catat. Floating P/L, komisi, swap, dan trade yang tidak dicatat tidak masuk.
- AI vision tidak menjamin sinyal benar. Selalu verifikasi harga dan setup di Exness.
- Risk 10–20% per trade sangat agresif. Lot minimum bisa membuat sistem menolak setup.
- Contract size 100, min lot 0.01, lot step 0.01 hanyalah asumsi awal; cek spesifikasi XAUUSD di akun Exness. Ubah env variables bila berbeda.
- Model OpenRouter harus mendukung input image. Set model sesuai daftar model vision di akun OpenRouter.
- Hosting dan PostgreSQL mungkin berbayar. Render starter service bukan jaminan gratis 24/7.

## Deploy tanpa laptop (bisa dari HP)
1. Buat database PostgreSQL online (contoh Neon atau Supabase), ambil connection string.
2. Buat repository GitHub privat dari file ZIP ini. Bisa lewat browser HP; upload isi folder yang sudah diekstrak.
3. Buat akun hosting (contoh Render), pilih New > Blueprint, hubungkan repo, lalu deploy `render.yaml`.
4. Isi environment variables:
   - `OPENROUTER_API_KEY`: API key OpenRouter (hanya di hosting, jangan di HTML atau chat).
   - `OPENROUTER_MODEL`: model vision yang mendukung image input.
   - `APP_PASSWORD`: password dashboard yang kuat.
   - `DATABASE_URL`: connection string PostgreSQL.
   - `ACCOUNT_BALANCE`: modal awal, default 10.
   - Periksa `XAU_CONTRACT_SIZE`, `XAU_MIN_LOT`, `XAU_LOT_STEP` di spesifikasi Exness.
5. Setelah deploy, buka URL Render dari Chrome HP, login dengan APP_PASSWORD.
6. Chrome Android: menu ⋮ > Add to Home screen / Install app.

## Local development
Python 3.11+, PostgreSQL, install requirements, set env vars, then:
`uvicorn app.main:app --reload`

## API endpoints
- `GET /health`
- `GET /api/status`
- `POST /api/analyze` multipart: files (1–4), labels (H4/H1/M15/M5), note
- `GET /api/analyses`
- `POST /api/journal`
- `GET /api/journal`
- `GET /api/equity`

All `/api/*` endpoints require `X-App-Password` header. OpenRouter key stays in server environment variables.
