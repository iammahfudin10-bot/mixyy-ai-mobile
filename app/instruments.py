"""Definisi instrumen. Mesin teknikal (smc.py) tidak lagi punya angka khusus emas: semua ukuran relatif ATR,
dan hal yang berbeda per pasar (pip, spread, kontrak) diambil dari sini. Menambah forex/kripto nanti = menambah baris."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Instrument:
    symbol: str
    pip: float          # 1 pip dalam satuan harga
    spread: float       # perkiraan spread tipikal (satuan harga), dipakai untuk buffer SL
    contract: float     # unit per 1 lot
    decimals: int
    td_symbol: str      # simbol di Twelve Data
    yahoo: tuple        # simbol cadangan Yahoo
    open24x7: bool = False


INSTRUMENTS = {
    "XAUUSD": Instrument("XAUUSD", 0.1, 0.30, 100.0, 2, "XAU/USD", ("XAUUSD=X", "GC=F")),
    # contoh siap pakai untuk tahap multi-pasar (belum diaktifkan di app):
    "EURUSD": Instrument("EURUSD", 0.0001, 0.00012, 100000.0, 5, "EUR/USD", ("EURUSD=X",)),
    "BTCUSD": Instrument("BTCUSD", 1.0, 20.0, 1.0, 2, "BTC/USD", ("BTC-USD",), True),
}
DEFAULT = INSTRUMENTS["XAUUSD"]
