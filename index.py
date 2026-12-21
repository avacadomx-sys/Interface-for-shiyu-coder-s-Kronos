# -*- coding: utf-8 -*-
"""
KRONOS TERMINAL
===============
A Bloomberg-terminal-style desktop interface for the Kronos financial
foundation model (https://github.com/shiyu-coder/Kronos).

* Live / historical market data for (almost) every market worldwide via Yahoo Finance
  (stocks on 60+ exchanges, indices, FX, futures, ETFs, crypto, yields).
* Candlestick charts with overlays, volume, zoom / pan / hover read-out.
* One-click Kronos forecasts (multi-path, probability band, hold-out backtest).
* Watchlist, world-markets monitor, symbol search, news, security description.

SETUP
-----
1. Put this file (and KronosTerminal.bat) inside your Kronos folder - the folder that
   contains the `model` directory and `requirements.txt`.
   (If it is somewhere else, the app asks you to pick the Kronos folder once.)
2. Double-click KronosTerminal.bat   (or run:  python kronos_terminal.py)

Missing Python packages are installed automatically on first start.
Kronos model weights are downloaded from Hugging Face the first time you run a forecast.

DISCLAIMER: Forecasts are experimental model output, not financial advice.
"""

# ==============================================================================
# CATEGORY 1 :: IMPORTS & ENVIRONMENT
# KRONOS TERMINAL - CODE MAP
#   1  Imports & environment            7  Helper functions (config, data, indicators)
#   2  App constants & paths            8  News & exchange-timezone helpers
#   3  Package bootstrap                9  Heatmap data & layout helpers
#   4  Third-party imports              10 Main application class (Terminal)
#   5  Theme & colours                  11 Program entry point
#   6  Static data (models, markets, help text)
# ==============================================================================
import os
import sys
import json
import math
import re
import time
import queue
import threading
import subprocess
import importlib
import importlib.util
import traceback
import webbrowser
import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")          # avoids OpenMP crash with torch + numpy on Windows
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import tkinter as tk
from tkinter import ttk, messagebox, filedialog


# ==============================================================================
# CATEGORY 2 :: APP CONSTANTS & PATHS
# ==============================================================================
APP_NAME = "Kronos Terminal"
RIGHT_PANE_WIDTH = 195     # fixed default width (pixels) of the right panel - change this number to resize
APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "KronosTerminal")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")



# ==============================================================================
# CATEGORY 3 :: PACKAGE BOOTSTRAP (auto-install of missing packages)
# ==============================================================================
# ----------------------------------------------------------------------------------------
# Bootstrap: make sure third-party packages exist (installs them automatically if missing)
# ----------------------------------------------------------------------------------------
def _fatal(msg):
    try:
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror(APP_NAME, msg)
        r.destroy()
    except Exception:
        pass
    print(msg)
    sys.exit(1)


def _pip(args):
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"] + list(args)
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd)


def bootstrap_packages():
    needed = [("numpy", "numpy"), ("pandas", "pandas"), ("matplotlib", "matplotlib"),
              ("requests", "requests"), ("yfinance", "yfinance"), ("plotly", "plotly")]
    missing = [pip_name for mod, pip_name in needed if importlib.util.find_spec(mod) is None]
    if missing:
        print("Installing missing packages:", ", ".join(missing))
        if _pip(missing) != 0:
            _fatal("Could not install: %s\n\nCheck your internet connection and run:\n"
                   "pip install %s" % (", ".join(missing), " ".join(missing)))
        importlib.invalidate_caches()
    # Yahoo changes its API often; very old yfinance versions stop working.
    try:
        from importlib.metadata import version
        parts = version("yfinance").split(".")
        ver = tuple(int(p) for p in parts[:3] if p.isdigit())
        if ver < (0, 2, 54):
            print("Upgrading yfinance ...")
            _pip(["-U", "yfinance"])
            importlib.invalidate_caches()
    except Exception:
        pass


bootstrap_packages()


# ==============================================================================
# CATEGORY 4 :: THIRD-PARTY IMPORTS
# ==============================================================================
import numpy as np
import pandas as pd
import requests
import yfinance as yf
import plotly.express as px
import plotly.graph_objects as go
try:
    from tkinterweb import HtmlFrame
except Exception:
    HtmlFrame = None
import matplotlib
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.ticker import FuncFormatter, MaxNLocator

matplotlib.rcParams["font.family"] = "monospace"
matplotlib.rcParams["font.monospace"] = ["Consolas", "DejaVu Sans Mono", "Courier New"]
matplotlib.rcParams["axes.unicode_minus"] = False


# ==============================================================================
# CATEGORY 5 :: THEME & COLOURS
# ==============================================================================
# ----------------------------------------------------------------------------------------
# Theme
# ----------------------------------------------------------------------------------------
FONT = "Consolas"
BG = "#000000"
PANEL = "#0A0A0A"
EDIT = "#1C1C1C"
AMBER = "#FFA028"
ORANGE = "#FF7A00"
WHITE = "#E8E8E8"
DIM = "#8C8C8C"
GREEN = "#27D17C"
RED = "#FF4D4F"
CYAN = "#2FC4F2"
YELLOW = "#FFD400"
MAGENTA = "#E040FB"
IMP = "#FF4FD8"        # imported-prediction overlay colour
IMP_UP = "#FF8AE6"
IMP_DN = "#A62A86"
LIVE_PERIOD = {"1m": "1d", "5m": "5d", "15m": "5d", "30m": "5d", "1h": "1mo", "1d": "3mo", "1wk": "1y", "1mo": "5y"}
LIVE_REFRESH_MS = 15000   # live panel refresh period (milliseconds)


# ==============================================================================
# CATEGORY 6 :: STATIC DATA (models, intervals, world markets, ticker guide, help text)
# ==============================================================================
# ----------------------------------------------------------------------------------------
# Static data
# ----------------------------------------------------------------------------------------
MODELS = {
    "Kronos-mini":  {"tokenizer": "NeoQuasar/Kronos-Tokenizer-2k",   "model": "NeoQuasar/Kronos-mini",  "ctx": 2048},
    "Kronos-small": {"tokenizer": "NeoQuasar/Kronos-Tokenizer-base", "model": "NeoQuasar/Kronos-small", "ctx": 512},
    "Kronos-base":  {"tokenizer": "NeoQuasar/Kronos-Tokenizer-base", "model": "NeoQuasar/Kronos-base",  "ctx": 512},
}

INTERVAL_PERIODS = {
    "1m":  ["1d", "5d", "7d"],
    "5m":  ["1d", "5d", "1mo", "60d"],
    "15m": ["1d", "5d", "1mo", "60d"],
    "30m": ["1d", "5d", "1mo", "60d"],
    "1h":  ["5d", "1mo", "3mo", "6mo", "1y", "2y"],
    "1d":  ["3mo", "6mo", "1y", "2y", "5y", "10y", "max"],
    "1wk": ["2y", "5y", "10y", "max"],
    "1mo": ["5y", "10y", "max"],
}
DEFAULT_PERIOD = {"1m": "5d", "5m": "1mo", "15m": "1mo", "30m": "1mo", "1h": "6mo",
                  "1d": "2y", "1wk": "10y", "1mo": "max"}

WORLD = [
    ("AMERICAS", [("S&P 500", "^GSPC"), ("Dow Jones", "^DJI"), ("Nasdaq Composite", "^IXIC"),
                  ("Nasdaq 100", "^NDX"), ("Russell 2000", "^RUT"), ("VIX", "^VIX"),
                  ("S&P/TSX Composite (CA)", "^GSPTSE"), ("Bovespa (BR)", "^BVSP"),
                  ("IPC (MX)", "^MXX"), ("Merval (AR)", "^MERV"), ("IPSA (CL)", "^IPSA")]),
    ("EUROPE", [("FTSE 100 (UK)", "^FTSE"), ("DAX (DE)", "^GDAXI"), ("CAC 40 (FR)", "^FCHI"),
                ("Euro Stoxx 50", "^STOXX50E"), ("STOXX Europe 600", "^STOXX"), ("IBEX 35 (ES)", "^IBEX"),
                ("FTSE MIB (IT)", "FTSEMIB.MI"), ("AEX (NL)", "^AEX"), ("SMI (CH)", "^SSMI"),
                ("OMX Stockholm 30", "^OMX"), ("BEL 20 (BE)", "^BFX"), ("WIG20 (PL)", "WIG20.WA"),
                ("BIST 100 (TR)", "XU100.IS")]),
    ("MIDDLE EAST & AFRICA", [("TA-125 (IL)", "^TA125.TA"), ("Tadawul (SA)", "^TASI.SR"),
                              ("JSE All Share (ZA)", "^J203.JO"), ("EGX 30 (EG)", "^CASE30")]),
    ("ASIA-PACIFIC", [("Nikkei 225 (JP)", "^N225"), ("Hang Seng (HK)", "^HSI"),
                      ("Shanghai Composite (CN)", "000001.SS"), ("Shenzhen Component (CN)", "399001.SZ"),
                      ("CSI 300 (CN)", "000300.SS"), ("KOSPI (KR)", "^KS11"), ("KOSDAQ (KR)", "^KQ11"),
                      ("TAIEX (TW)", "^TWII"), ("NIFTY 50 (IN)", "^NSEI"), ("SENSEX (IN)", "^BSESN"),
                      ("NIFTY Bank (IN)", "^NSEBANK"), ("Straits Times (SG)", "^STI"),
                      ("ASX 200 (AU)", "^AXJO"), ("NZX 50 (NZ)", "^NZ50"), ("Jakarta Comp. (ID)", "^JKSE"),
                      ("FTSE KLCI (MY)", "^KLSE"), ("SET (TH)", "^SET.BK"), ("PSEi (PH)", "PSEI.PS")]),
    ("CURRENCIES", [("EUR/USD", "EURUSD=X"), ("GBP/USD", "GBPUSD=X"), ("USD/JPY", "JPY=X"),
                    ("USD/INR", "INR=X"), ("EUR/INR", "EURINR=X"), ("USD/CNY", "CNY=X"),
                    ("AUD/USD", "AUDUSD=X"), ("USD/CAD", "CAD=X"), ("USD/CHF", "CHF=X"),
                    ("USD/BRL", "BRL=X"), ("US Dollar Index", "DX-Y.NYB")]),
    ("COMMODITIES", [("Gold", "GC=F"), ("Silver", "SI=F"), ("Platinum", "PL=F"), ("WTI Crude", "CL=F"),
                     ("Brent Crude", "BZ=F"), ("Natural Gas", "NG=F"), ("Copper", "HG=F"),
                     ("Wheat", "ZW=F"), ("Corn", "ZC=F")]),
    ("CRYPTO", [("Bitcoin", "BTC-USD"), ("Ethereum", "ETH-USD"), ("BNB", "BNB-USD"),
                ("Solana", "SOL-USD"), ("XRP", "XRP-USD"), ("Dogecoin", "DOGE-USD"), ("Cardano", "ADA-USD")]),
    ("US RATES (yield %)", [("US 13-Week", "^IRX"), ("US 5-Year", "^FVX"), ("US 10-Year", "^TNX"),
                            ("US 30-Year", "^TYX")]),
]

DEFAULT_WATCH = ["^GSPC", "^NSEI", "^N225", "^FTSE", "AAPL", "RELIANCE.NS", "BTC-USD", "EURUSD=X", "GC=F"]

# Bloomberg-style country/exchange codes  ->  Yahoo Finance suffix  (e.g. "RELIANCE IN EQUITY")
BBG_CODES = {
    "US": "", "UN": "", "UW": "", "IN": ".NS", "IB": ".BO", "LN": ".L", "JT": ".T", "JP": ".T", "HK": ".HK",
    "GR": ".DE", "GY": ".DE", "FP": ".PA", "IM": ".MI", "SM": ".MC", "NA": ".AS", "SW": ".SW", "CN": ".TO",
    "AU": ".AX", "KS": ".KS", "KQ": ".KQ", "TT": ".TW", "SP": ".SI", "BZ": ".SA", "MM": ".MX", "SJ": ".JO",
    "SS": ".ST", "NO": ".OL", "DC": ".CO", "FH": ".HE", "BB": ".BR", "ID": ".IR", "PL": ".LS", "AV": ".VI",
    "TI": ".IS", "IJ": ".JK", "MK": ".KL", "TB": ".BK", "PM": ".PS", "NZ": ".NZ", "IT": ".TA", "PW": ".WA",
    "SR": ".SR", "QD": ".QA",
}
SEC_WORDS = {"EQUITY", "INDEX", "CURNCY", "COMDTY", "CORP", "GOVT", "PFD", "MUNI", "MTGE"}

SUFFIX_GUIDE = """\
TICKER FORMAT FOR WORLDWIDE MARKETS  (type these straight into the command line)

  AMERICAS      (none)  US stocks / ETFs      AAPL  MSFT  SPY
                .TO Toronto    .V TSX-Venture   .CN CSE    .MX Mexico   .SA Brazil B3
                .BA Buenos Aires   .SN Santiago
  EUROPE        .L London   .DE Xetra   .F Frankfurt   .PA Paris   .AS Amsterdam
                .BR Brussels   .LS Lisbon   .MI Milan   .MC Madrid   .SW Swiss
                .VI Vienna   .ST Stockholm   .OL Oslo   .CO Copenhagen   .HE Helsinki
                .IR Dublin   .AT Athens   .WA Warsaw   .PR Prague   .BD Budapest   .IS Istanbul
  MIDDLE EAST   .TA Tel Aviv   .SR Saudi Tadawul   .QA Qatar   .CA Egypt
  AFRICA        .JO Johannesburg
  ASIA-PACIFIC  .NS NSE India   .BO BSE India   .T Tokyo   .HK Hong Kong   .SS Shanghai
                .SZ Shenzhen   .KS KOSPI   .KQ KOSDAQ   .TW Taiwan   .TWO Taipei OTC
                .SI Singapore   .KL Malaysia   .JK Indonesia   .BK Thailand   .PS Philippines
                .AX Australia   .NZ New Zealand
  OTHER         ^GSPC ^N225 ^FTSE ...  indices      EURUSD=X  JPY=X  INR=X   FX
                GC=F  CL=F  NG=F   futures           BTC-USD  ETH-USD   crypto

  Examples:  RELIANCE.NS   7203.T   0700.HK   SAP.DE   BHP.AX   005930.KS   VOD.L   ^NSEI
  Bloomberg style also works:   RELIANCE IN EQUITY      7203 JT EQUITY      VOD LN EQUITY
  Not sure of the ticker?  SECF <company name>  (e.g.  SECF toyota)
"""

HELP_TEXT = """\
KRONOS TERMINAL  -  QUICK REFERENCE
=====================================================================================

COMMAND LINE (top bar, press ENTER; UP/DOWN recalls history)
  <TICKER>              load a security           AAPL   RELIANCE.NS   ^N225   BTC-USD
  <TICKER> <CODE> EQUITY  Bloomberg style         VOD LN EQUITY   7203 JT EQUITY
  <TICKER> FCST         load it and run a Kronos forecast right away
  FCST [horizon]        run a Kronos forecast on the loaded security (optional bars ahead)
  GP                    price chart tab
  WEI                   world markets monitor (indices, FX, commodities, crypto, yields)
  SECF <text>           search any security worldwide by name / ticker
  DES                   security description        NEWS   headlines
  ADD [ticker]          add to watchlist           DEL [ticker]   remove from watchlist
  INT <interval>        1m 5m 15m 30m 1h 1d 1wk 1mo        PER <period>   1d 5d 1mo 3mo 6mo 1y 2y 5y 10y max
  MODEL <name>          mini | small | base
  REFRESH               refresh watchlist and world monitor
  KDIR                  choose the folder where Kronos is installed
  IMPORT                import a predictions .csv and overlay it on the chart
  CLRIMP                remove the imported prediction overlay
  HELP                  this page             EXIT   quit

FUNCTION KEYS
  F1 Help   F2 Chart   F3 World markets   F4 Refresh   F5 Search
  ESC  focus command line

CHART
  mouse wheel = zoom   |   drag = pan   |   double-click = reset view   |   hover = OHLCV read-out
  hover a candle or line = floating data box (OHLCV, indicators, forecast and imported values)

WATCHLIST
  drag a row to reorder it, or select it and press UP / DOWN (keyboard: Alt+Up / Alt+Down)

RIGHT PANEL VIEWS (buttons above the text box)
  LIVE DATA       live quote, technical snapshot and a live tape of the latest bars (auto-refresh)
  FORECAST        Kronos forecast summary and table
  IMPORT COMPARE  statistics of an imported prediction CSV compared with the real prices

KRONOS FORECAST ENGINE (right panel)
  Model        Kronos-mini (2048 context), Kronos-small / Kronos-base (512 context)
  Lookback     history bars fed to the model (capped by the model's context window)
  Horizon      number of future bars to predict
  Temperature  sampling temperature T            Top-p   nucleus sampling probability
  Paths        number of independent sampled forecasts; the result shows their mean,
               a P10-P90 band and the share of paths that end above the last close
  Backtest     hold out the last <horizon> bars, forecast them, and compare with reality
               (MAPE, direction accuracy, P10-P90 coverage)
  Device       auto = GPU if CUDA is available, otherwise CPU

  First forecast downloads the model from Hugging Face (needs internet once).
  Forecasts are statistical model output. They are NOT financial advice.

DATA
  Source: Yahoo Finance through the `yfinance` package. Many exchanges are delayed 15+ min.
  Intraday history limits: 1m = 7 days, 5m-30m = 60 days, 1h = 2 years.
"""



# ==============================================================================
# CATEGORY 7.1 :: HELPERS - config, formatting, symbol search, news parsing
# ==============================================================================
# ----------------------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------------------
def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def is_kronos_dir(path):
    if not path or not os.path.isdir(path):
        return False
    m = os.path.join(path, "model")
    return os.path.isdir(m) and (os.path.isfile(os.path.join(m, "kronos.py")) or
                                 os.path.isfile(os.path.join(m, "__init__.py")))


def find_kronos_dir(cfg):
    cands = [cfg.get("kronos_dir"), APP_DIR, os.getcwd(), os.path.dirname(APP_DIR)]
    for base in (APP_DIR, os.path.dirname(APP_DIR)):
        try:
            for name in os.listdir(base):
                cands.append(os.path.join(base, name))
        except Exception:
            pass
    for c in cands:
        if is_kronos_dir(c):
            return os.path.abspath(c)
    return None


def fmt_price(v, sym=""):
    try:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return "--"
        av = abs(float(v))
        if sym.endswith("=X"):
            d = 3 if av >= 20 else 5
        elif av >= 1:
            d = 2
        else:
            d = 5
        return f"{float(v):,.{d}f}"
    except Exception:
        return "--"


def fmt_big(v):
    try:
        v = float(v)
        if math.isnan(v):
            return "--"
        a = abs(v)
        for d, s in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
            if a >= d:
                return f"{v / d:.2f}{s}"
        return f"{v:.0f}"
    except Exception:
        return "--"



# ==============================================================================
# CATEGORY 7.2 :: HELPERS - market data fetching
# ==============================================================================
def fetch_history(sym, period, interval):
    t = yf.Ticker(sym)
    df = t.history(period=period, interval=interval, auto_adjust=False)
    if df is None or df.empty:
        raise ValueError(f"No data returned for '{sym}' ({interval} / {period}). "
                         f"Check the ticker (try SECF <name>) or choose another interval/period.")
    # Some yfinance versions return MultiIndex columns even for one ticker.
    if isinstance(df.columns, pd.MultiIndex):
        for level in range(df.columns.nlevels):
            vals = set(str(x) for x in df.columns.get_level_values(level))
            if {"Open", "High", "Low", "Close"}.issubset(vals):
                df.columns = df.columns.get_level_values(level)
                break
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [next((str(part) for part in col if str(part) in {"Open", "High", "Low", "Close", "Adj Close", "Volume"}), str(col[-1])) for col in df.columns]
    for col in ("Open", "High", "Low", "Close"):
        if col not in df.columns:
            raise ValueError(f"Data for '{sym}' is missing column {col}. Available columns: {list(df.columns)}")
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df.index = idx
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    df["Volume"] = df["Volume"].fillna(0.0)
    df = df.astype("float64")
    if len(df) < 2:
        raise ValueError(f"Not enough data for '{sym}' ({len(df)} bar).")
    return df


def fetch_quote(sym):
    """Returns (last, change, change%) based on the last two daily closes, or None."""
    try:
        h = yf.Ticker(sym).history(period="5d", interval="1d", auto_adjust=False)
        c = h["Close"].dropna()
        if len(c) == 0:
            return None
        last = float(c.iloc[-1])
        prev = float(c.iloc[-2]) if len(c) > 1 else last
        chg = last - prev
        pct = (last / prev - 1.0) * 100.0 if prev else 0.0
        return last, chg, pct
    except Exception:
        return None


def search_symbols(query):
    quotes = []
    try:
        s = yf.Search(query, max_results=25)
        quotes = list(getattr(s, "quotes", None) or [])
    except Exception:
        quotes = []
    if not quotes:
        r = requests.get("https://query2.finance.yahoo.com/v1/finance/search",
                         params={"q": query, "quotesCount": 25, "newsCount": 0},
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        r.raise_for_status()
        quotes = r.json().get("quotes", [])
    out = []
    for it in quotes:
        sym = it.get("symbol")
        if not sym:
            continue
        name = it.get("longname") or it.get("shortname") or ""
        out.append((sym, name, it.get("quoteType", ""), it.get("exchDisp") or it.get("exchange", "")))
    return out


def parse_news(item):
    c = item.get("content") if isinstance(item.get("content"), dict) else item
    title = c.get("title") or item.get("title") or ""
    when = c.get("pubDate") or c.get("displayTime") or ""
    if not when and item.get("providerPublishTime"):
        try:
            when = dt.datetime.fromtimestamp(int(item["providerPublishTime"])).strftime("%Y-%m-%d %H:%M")
        except Exception:
            when = ""
    when = str(when).replace("T", " ")[:16]
    prov = c.get("provider")
    source = prov.get("displayName", "") if isinstance(prov, dict) else (item.get("publisher") or "")
    url = ""
    for key in ("canonicalUrl", "clickThroughUrl"):
        if isinstance(c.get(key), dict) and c[key].get("url"):
            url = c[key]["url"]
            break
    if not url:
        url = item.get("link", "") or ""
    return when, source, title, url



# ==============================================================================
# CATEGORY 7.3 :: HELPERS - chart & time utilities
# ==============================================================================
def future_timestamps(index, n, interval):
    """Future bar timestamps that respect weekends and the intraday session pattern."""
    idx = pd.DatetimeIndex(index)
    last = idx[-1]
    weekend = bool((idx.dayofweek >= 5).any())
    if interval == "1mo":
        return pd.DatetimeIndex([last + pd.DateOffset(months=i) for i in range(1, n + 1)])
    if interval == "1wk":
        return pd.DatetimeIndex([last + pd.Timedelta(weeks=i) for i in range(1, n + 1)])
    if interval == "1d":
        out, d = [], last
        while len(out) < n:
            d = d + pd.Timedelta(days=1)
            if weekend or d.dayofweek < 5:
                out.append(d)
        return pd.DatetimeIndex(out)
    norm = idx.normalize()
    counts = pd.Series(norm).value_counts()
    days = sorted(counts.index)[-6:]
    ref = days[0]
    for d in days:
        if counts[d] >= counts[ref]:
            ref = d
    slots = sorted(set((t.hour, t.minute, t.second) for t in idx[np.asarray(norm == ref)]))
    out = []
    day = last.normalize()
    for hh, mm, ss in slots:
        ts = day + pd.Timedelta(hours=hh, minutes=mm, seconds=ss)
        if ts > last:
            out.append(ts)
    guard = 0
    while len(out) < n and guard < 100000:
        guard += 1
        day = day + pd.Timedelta(days=1)
        if not weekend and day.dayofweek >= 5:
            continue
        for hh, mm, ss in slots:
            out.append(day + pd.Timedelta(hours=hh, minutes=mm, seconds=ss))
    return pd.DatetimeIndex(out[:n])


def draw_candles(ax, xs, o, h, l, c, width=0.65, alpha=1.0, tiny=0.0, up=GREEN, dn=RED):
    cols = [up if u else dn for u in (c >= o)]
    ax.vlines(xs, l, h, colors=cols, linewidth=1.0, alpha=alpha, zorder=2)
    body = np.abs(c - o)
    body = np.where(body < tiny, tiny, body)
    ax.bar(xs, body, width=width, bottom=np.minimum(o, c), color=cols, edgecolor=cols,
           linewidth=0.6, alpha=alpha, zorder=3)



# ==============================================================================
# CATEGORY 7.4 :: HELPERS - prediction CSV import
# ==============================================================================
def _parse_dt(s):
    """Parse a column of timestamps (strings, epoch numbers, tz-aware) into naive datetimes."""
    if pd.api.types.is_numeric_dtype(s):
        v = pd.to_numeric(s, errors="coerce")
        mx = float(v.abs().max()) if len(v) else 0.0
        ts = pd.to_datetime(v, unit="ms" if mx > 1e11 else "s", errors="coerce")
    else:
        ts = pd.to_datetime(s, errors="coerce")
        if ts.isna().all() or ts.dtype == object:
            ts = pd.to_datetime(s, errors="coerce", utc=True)
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_localize(None)
    return ts


def read_prediction_csv(path):
    """Reads a predictions CSV (for example one written by EXPORT CSV) into a DataFrame with a
    DatetimeIndex and any of the columns: close (always), open, high, low, p10, p90."""
    raw, last_err = None, None
    for enc in ("utf-8-sig", "latin-1"):
        try:
            raw = pd.read_csv(path, sep=None, engine="python", encoding=enc, comment="#")
            break
        except Exception as e:
            last_err = e
    if raw is None:
        raise ValueError(f"Cannot read the file as CSV ({last_err}).")
    if raw.empty:
        raise ValueError("The file contains no rows.")
    raw.columns = [str(c).strip().lower().replace(" ", "_") for c in raw.columns]
    cols = list(raw.columns)
    order = ("timestamp", "datetime", "date", "time", "ds", "dt", "index", "unnamed:_0")
    tcol = next((c for c in order if c in cols), cols[0])
    ts = _parse_dt(raw[tcol])
    if ts.isna().all():
        raise ValueError(f"Could not read dates/times from column '{tcol}'.")

    def pick(*names):
        for nme in names:
            if nme in cols and nme != tcol:
                return nme
        return None

    c_close = pick("close", "pred_close", "predicted_close", "close_pred", "forecast_close", "prediction",
                   "predicted", "forecast", "pred", "yhat", "close_mean", "mean", "price", "value")
    if c_close is None:
        for c in cols:
            if c != tcol and pd.api.types.is_numeric_dtype(raw[c]):
                c_close = c
                break
    if c_close is None:
        raise ValueError("No numeric price / prediction column found (expected a column such as 'close').")
    data = {"close": pd.to_numeric(raw[c_close], errors="coerce")}
    for f in ("open", "high", "low"):
        cn = pick(f, f"pred_{f}", f"predicted_{f}", f"{f}_pred", f"forecast_{f}")
        if cn:
            data[f] = pd.to_numeric(raw[cn], errors="coerce")
    cn = pick("close_p10", "p10", "lower", "yhat_lower", "lower_bound", "low_band")
    if cn:
        data["p10"] = pd.to_numeric(raw[cn], errors="coerce")
    cn = pick("close_p90", "p90", "upper", "yhat_upper", "upper_bound", "high_band")
    if cn:
        data["p90"] = pd.to_numeric(raw[cn], errors="coerce")
    out = pd.DataFrame(data)
    out.index = pd.DatetimeIndex(ts)
    out = out[out.index.notna()].dropna(subset=["close"])
    out = out[~out.index.duplicated(keep="last")].sort_index()
    if out.empty:
        raise ValueError("No valid rows (timestamp + close) were found in the file.")
    return out.astype("float64")



# ==============================================================================
# CATEGORY 7.5 :: HELPERS - technical indicators
# ==============================================================================
def compute_indicators(df):
    """RSI(14), MACD(12,26,9), SMAs, ATR(14) and 20-bar volatility from the loaded bars."""
    out = dict(rsi=None, macd=None, macd_hist=None, sma20=None, sma50=None, sma200=None,
               vol_sd=None, atr=None, atr_pct=None, last=None)
    try:
        c = df["Close"].astype(float)
        h = df["High"].astype(float)
        l = df["Low"].astype(float)
        n = len(c)
        last = float(c.iloc[-1])
        out["last"] = last
        if n >= 15:
            d = c.diff()
            ru = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
            rd = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
            u, dn = float(ru.iloc[-1]), float(rd.iloc[-1])
            out["rsi"] = 100.0 if dn == 0 and u > 0 else 50.0 if dn == 0 else 100.0 - 100.0 / (1.0 + u / dn)
            tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
            atr = float(tr.ewm(alpha=1 / 14, adjust=False).mean().iloc[-1])
            out["atr"], out["atr_pct"] = atr, (atr / last * 100.0 if last else None)
        if n >= 35:
            macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
            sig = macd.ewm(span=9, adjust=False).mean()
            out["macd"], out["macd_hist"] = float(macd.iloc[-1]), float((macd - sig).iloc[-1])
        for w in (20, 50, 200):
            if n >= w:
                out[f"sma{w}"] = float(c.rolling(w).mean().iloc[-1])
        r = c.pct_change().dropna().tail(20)
        if len(r) >= 5:
            out["vol_sd"] = float(r.std() * 100.0)
    except Exception:
        pass
    return out




# ==============================================================================
# CATEGORY 8.1 :: NEWS - page metadata parser
# ==============================================================================
# ----------------------------------------------------------------------------------------
# Non-AI company news: Google News RSS + GDELT DOC API
# ----------------------------------------------------------------------------------------
class _PageMetadataParser(HTMLParser):
    """Extract readable text and common summary/author metadata from article HTML."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.title_parts = []
        self.in_title = False
        self.text_parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = {str(k).lower(): (v or '') for k, v in attrs}
        if tag.lower() == 'meta':
            key = (a.get('property') or a.get('name') or a.get('itemprop') or '').lower()
            val = a.get('content', '').strip()
            if key and val and key not in self.meta:
                self.meta[key] = val
        elif tag.lower() == 'title':
            self.in_title = True
        elif tag.lower() in ('script', 'style', 'noscript', 'svg'):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag.lower() == 'title':
            self.in_title = False
        elif tag.lower() in ('script', 'style', 'noscript', 'svg') and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        value = ' '.join((data or '').split())
        if not value:
            return
        if self.in_title:
            self.title_parts.append(value)
        if not self._skip:
            self.text_parts.append(value)



# ==============================================================================
# CATEGORY 8.2 :: NEWS - exchange timezone helpers
# ==============================================================================
# Best-effort exchange timezone mapping based on Yahoo Finance ticker suffixes.
# The timezone is resolved for the currently selected instrument and used for displayed times.
def exchange_timezone_name(symbol):
    sym = (symbol or "").upper().strip()
    if sym.endswith((".NS", ".BO")): return "Asia/Kolkata"
    if sym.endswith(".L"): return "Europe/London"
    if sym.endswith((".DE", ".F", ".PA", ".AS", ".MI", ".MC", ".BR", ".VI", ".SW")): return "Europe/Berlin" if sym.endswith((".DE", ".F")) else ("Europe/Paris" if sym.endswith(".PA") else ("Europe/Amsterdam" if sym.endswith(".AS") else ("Europe/Rome" if sym.endswith(".MI") else ("Europe/Madrid" if sym.endswith(".MC") else ("Europe/Brussels" if sym.endswith(".BR") else ("Europe/Vienna" if sym.endswith(".VI") else "Europe/Zurich"))))))
    if sym.endswith((".T", ".JP")): return "Asia/Tokyo"
    if sym.endswith((".HK",)): return "Asia/Hong_Kong"
    if sym.endswith((".SS", ".SZ")): return "Asia/Shanghai"
    if sym.endswith((".KS", ".KQ")): return "Asia/Seoul"
    if sym.endswith((".TW", ".TWO")): return "Asia/Taipei"
    if sym.endswith(".AX"): return "Australia/Sydney"
    if sym.endswith(".NZ"): return "Pacific/Auckland"
    if sym.endswith(".SI"): return "Asia/Singapore"
    if sym.endswith(".KL"): return "Asia/Kuala_Lumpur"
    if sym.endswith(".JK"): return "Asia/Jakarta"
    if sym.endswith(".BK"): return "Asia/Bangkok"
    if sym.endswith(".PS"): return "Asia/Manila"
    if sym.endswith(".TO"): return "America/Toronto"
    if sym.endswith((".V", ".CN")): return "America/Vancouver"
    if sym.endswith(".SA"): return "America/Sao_Paulo"
    if sym.endswith(".MX"): return "America/Mexico_City"
    if sym.endswith(".IL"): return "Asia/Jerusalem"
    if sym.endswith(".JO"): return "Africa/Johannesburg"
    if sym.endswith(".ME"): return "Europe/Moscow"
    if sym.endswith(".IS"): return "Europe/Istanbul"
    if sym.endswith(".DU"): return "Asia/Dubai"
    if sym.endswith(".WA"): return "Europe/Warsaw"
    if sym.endswith(".ST"): return "Europe/Stockholm"
    if sym.endswith(".OL"): return "Europe/Oslo"
    if sym.endswith(".CO"): return "Europe/Copenhagen"
    if sym.endswith(".HE"): return "Europe/Helsinki"
    if sym.endswith(".TA"): return "Asia/Jerusalem"
    if sym.endswith((".N", ".O", ".NY", ".NASDAQ")) or sym.startswith("^"): return "America/New_York"
    # Most unsuffixed US equities are listed in New York; global indices/FX use UTC as fallback.
    if re.fullmatch(r"[A-Z]{1,5}", sym): return "America/New_York"
    return "UTC"

def market_zone(symbol):
    name = exchange_timezone_name(symbol)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, Exception):
        return dt.timezone.utc

def market_time(value, symbol, fmt="%Y-%m-%d %H:%M:%S"):
    try:
        stamp = value.to_pydatetime() if hasattr(value, "to_pydatetime") else value
        if not isinstance(stamp, dt.datetime):
            stamp = dt.datetime.fromisoformat(str(stamp))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=dt.timezone.utc)
        stamp = stamp.astimezone(market_zone(symbol))
        return stamp.strftime(fmt) + " " + stamp.tzname()
    except Exception:
        return str(value)

def _parse_pub_date(value):
    if not value:
        return None
    try:
        d = parsedate_to_datetime(value)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    except Exception:
        try:
            d = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            return d.astimezone(dt.timezone.utc)
        except Exception:
            return None


def _normalise_article_url(url):
    url = (url or '').strip()
    if url.startswith('//'):
        return 'https:' + url
    return url


def _extract_article_metadata(url, fallback_summary=''):
    """Fetch publisher metadata. Full text is rendered separately in the embedded reader."""
    result = {'summary': fallback_summary or '', 'author': 'Unknown'}
    try:
        response = requests.get(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) KronosTerminal/1.0'}, timeout=12)
        response.raise_for_status()
        parser = _PageMetadataParser()
        parser.feed(response.text[:1_500_000])
        meta = parser.meta
        summary = (meta.get('og:description') or meta.get('twitter:description') or
                   meta.get('description') or meta.get('parsely-description') or '').strip()
        author = (meta.get('author') or meta.get('article:author') or meta.get('parsely-author') or
                  meta.get('byl') or meta.get('dc.creator') or meta.get('sailthru.author') or '').strip()
        if summary:
            result['summary'] = summary
        if author:
            result['author'] = author
    except Exception:
        pass
    return result



# ==============================================================================
# CATEGORY 8.3 :: NEWS - company news fetcher
# ==============================================================================
def fetch_company_news(company, symbol, days=365):
    """Merge all returned Google News RSS results and GDELT's available recent results.

    Google News RSS is an undocumented feed and its coverage/count can vary. GDELT DOC
    currently exposes a rolling three-month window. The function keeps all distinct
    results returned by both sources, rather than imposing an arbitrary 20/25 limit.
    """
    now = dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(days=int(days))
    candidates = []
    errors = []
    query_terms = []
    company = (company or '').strip()
    symbol = (symbol or '').strip()
    if company and company.lower() != symbol.lower():
        query_terms.append(f'"{company}"')
    if symbol:
        query_terms.append(f'"{symbol}"')
    query = ' OR '.join(query_terms) if len(query_terms) > 1 else (query_terms[0] if query_terms else symbol)

    # Google News RSS: best-effort year-long search, with source summary when provided.
    try:
        rss_url = 'https://news.google.com/rss/search?' + urllib.parse.urlencode({
            'q': f'{query} when:{int(days)}d', 'hl': 'en-IN', 'gl': 'IN', 'ceid': 'IN:en'})
        r = requests.get(rss_url, headers={'User-Agent': 'Mozilla/5.0 KronosTerminal/1.0'}, timeout=25)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        for node in root.findall('.//item'):
            title = (node.findtext('title') or '').strip()
            url = _normalise_article_url(node.findtext('link') or '')
            date = _parse_pub_date(node.findtext('pubDate') or '')
            source_node = node.find('source')
            source = ((source_node.text or '').strip() if source_node is not None else '') or 'Unknown'
            desc = (node.findtext('description') or '').strip()
            # Google RSS descriptions often contain only title/source; page metadata is fetched below.
            if date and cutoff <= date <= now and title and url:
                candidates.append({'date_dt': date, 'date': date.strftime('%Y-%m-%d %H:%M UTC'),
                                   'source': source, 'title': title, 'url': url,
                                   'summary': desc, 'author': 'Unknown', 'provider': 'Google News'})
    except Exception as e:
        errors.append(f'Google News RSS: {e}')

    # GDELT DOC API covers the rolling last three months; query is encoded by requests.
    try:
        gdelt_query = query if query else symbol
        params = {'query': gdelt_query, 'mode': 'ArtList', 'format': 'json',
                  'maxrecords': 250, 'sort': 'HybridRel', 'timespan': '3m'}
        r = requests.get('https://api.gdeltproject.org/api/v2/doc/doc', params=params,
                         headers={'User-Agent': 'Mozilla/5.0 KronosTerminal/1.0'}, timeout=35)
        r.raise_for_status()
        data = r.json()
        for article in data.get('articles', []) or []:
            title = (article.get('title') or '').strip()
            url = _normalise_article_url(article.get('url') or article.get('url_mobile') or '')
            date = _parse_pub_date(article.get('seendate') or '')
            domain = (article.get('domain') or '').strip()
            source = domain or 'Unknown'
            if date and cutoff <= date <= now and title and url:
                candidates.append({'date_dt': date, 'date': date.strftime('%Y-%m-%d %H:%M UTC'),
                                   'source': source, 'title': title, 'url': url,
                                   'summary': '', 'author': 'Unknown', 'provider': 'GDELT'})
    except Exception as e:
        errors.append(f'GDELT: {e}')

    # Deduplicate by canonical URL and normalised title. Preserve publisher/date metadata.
    merged, seen = [], set()
    for item in sorted(candidates, key=lambda x: x['date_dt'], reverse=True):
        key_url = re.sub(r'[?#].*$', '', item['url']).rstrip('/').lower()
        key_title = re.sub(r'\W+', ' ', item['title'].lower()).strip()
        key = key_url or key_title
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(item)
    # No author or summary scraping: the news table intentionally displays headlines only.
    for item in merged:
        if item["source"] in ("Unknown", "news.google.com"):
            try:
                item["source"] = urllib.parse.urlparse(item["url"]).netloc.removeprefix("www.") or "Unknown"
            except Exception:
                pass
    return merged, errors



# ==============================================================================
# CATEGORY 9 :: HEATMAP DATA & LAYOUT HELPERS
# ==============================================================================
# ----------------------------------------------------------------------------------------
# Application
# ----------------------------------------------------------------------------------------
# Curated heatmap universes. These are representative liquid constituents, not a claim
# to contain every security in each exchange/index. Yahoo Finance coverage varies.
HEATMAP_UNIVERSES = {
    "S&P 500 (representative)": ["AAPL","MSFT","NVDA","AMZN","GOOGL","META","BRK-B","LLY","AVGO","JPM","TSLA","WMT","XOM","V","MA","COST","ORCL","NFLX","HD","PG","JNJ","ABBV","BAC","KO","CRM","CVX","MRK","AMD","PEP","ADBE","TMO","CSCO","MCD","ACN","LIN","WFC","IBM","GE","QCOM","CAT"],
    "NASDAQ 100 (representative)": ["AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX","AMD","ADBE","PEP","CSCO","TMUS","INTU","QCOM","TXN","AMGN","HON","INTC","AMAT","BKNG","ISRG","VRTX","LRCX","PANW","ADI","MU","SBUX"],
    "Dow Jones 30 (representative)": ["AAPL","MSFT","AMZN","NVDA","JPM","V","UNH","HD","PG","GS","CAT","CRM","MCD","IBM","AXP","AMGN","HON","JNJ","KO","CVX","MRK","WMT","DIS","BA","MMM","NKE","SHW","TRV","VZ","CSCO"],
    "NIFTY 50 (representative)": ["RELIANCE.NS","TCS.NS","HDFCBANK.NS","ICICIBANK.NS","INFY.NS","BHARTIARTL.NS","SBIN.NS","ITC.NS","LICI.NS","HINDUNILVR.NS","LT.NS","BAJFINANCE.NS","MARUTI.NS","HCLTECH.NS","KOTAKBANK.NS","SUNPHARMA.NS","AXISBANK.NS","NTPC.NS","TATAMOTORS.NS","TITAN.NS","ONGC.NS","POWERGRID.NS","ULTRACEMCO.NS","ASIANPAINT.NS","WIPRO.NS","ADANIENT.NS","ADANIPORTS.NS","COALINDIA.NS","JSWSTEEL.NS","TATASTEEL.NS"],
    "FTSE 100 (representative)": ["SHEL.L","AZN.L","HSBA.L","BP.L","ULVR.L","GSK.L","RIO.L","DGE.L","BATS.L","REL.L","LSEG.L","BARC.L","LLOY.L","VOD.L","NG.L","RR.L","GLEN.L","AAL.L","PRU.L","EXPN.L"],
    "DAX 40 (representative)": ["SAP.DE","SIE.DE","ALV.DE","DTE.DE","AIR.DE","MBG.DE","BMW.DE","BAS.DE","MUV2.DE","IFX.DE","ADS.DE","DBK.DE","RWE.DE","VOW3.DE","HEN3.DE","EOAN.DE","DHL.DE","BEI.DE","FRE.DE","ZAL.DE"],
    "CAC 40 (representative)": ["MC.PA","OR.PA","TTE.PA","RMS.PA","SAN.PA","AIR.PA","SU.PA","AI.PA","BNP.PA","CS.PA","DG.PA","SAF.PA","EL.PA","KER.PA","BN.PA","CAP.PA","ORA.PA","ENGI.PA","VIV.PA","ACA.PA"],
    "Nikkei 225 (representative)": ["7203.T","6758.T","8306.T","9984.T","6861.T","6501.T","9432.T","8035.T","6098.T","7974.T","4063.T","8058.T","8766.T","4502.T","6954.T","9433.T","6367.T","7267.T","8316.T","8411.T"],
    "Hang Seng (representative)": ["0700.HK","9988.HK","0005.HK","0941.HK","1299.HK","3690.HK","9618.HK","1810.HK","0388.HK","2318.HK","0939.HK","1398.HK","0883.HK","0011.HK","0001.HK","0002.HK","0669.HK","1024.HK","2015.HK","9999.HK"],
    "ASX 200 (representative)": ["CBA.AX","BHP.AX","CSL.AX","NAB.AX","WBC.AX","ANZ.AX","FMG.AX","WES.AX","MQG.AX","WOW.AX","TLS.AX","RIO.AX","ALL.AX","GMG.AX","REA.AX","COL.AX","TCL.AX","WDS.AX","STO.AX","QBE.AX"],
    "TSX 60 (representative)": ["RY.TO","TD.TO","SHOP.TO","ENB.TO","CNR.TO","BNS.TO","BMO.TO","CNQ.TO","SU.TO","CP.TO","TRP.TO","ATD.TO","BAM.TO","MFC.TO","CM.TO","WCN.TO","ABX.TO","NTR.TO","FNV.TO","GIB-A.TO"],
    "US market (large liquid stocks)": ["AAPL","MSFT","NVDA","AMZN","GOOGL","META","BRK-B","LLY","AVGO","JPM","TSLA","WMT","XOM","V","MA","COST","ORCL","NFLX","HD","PG","JNJ","ABBV","BAC","KO","CRM","CVX","MRK","AMD","PEP","ADBE","TMO","CSCO","MCD","ACN","LIN","WFC","IBM","GE","QCOM","CAT"],
    "India NSE (large liquid stocks)": ["RELIANCE.NS","TCS.NS","HDFCBANK.NS","ICICIBANK.NS","INFY.NS","BHARTIARTL.NS","SBIN.NS","ITC.NS","LT.NS","BAJFINANCE.NS","MARUTI.NS","HCLTECH.NS","KOTAKBANK.NS","SUNPHARMA.NS","AXISBANK.NS","NTPC.NS","TATAMOTORS.NS","TITAN.NS","ONGC.NS","POWERGRID.NS","ULTRACEMCO.NS","WIPRO.NS","ADANIENT.NS","ADANIPORTS.NS","COALINDIA.NS"],
    "Japan market (large liquid stocks)": ["7203.T","6758.T","8306.T","9984.T","6861.T","6501.T","9432.T","8035.T","6098.T","7974.T","4063.T","8058.T","8766.T","4502.T","6954.T","9433.T","6367.T","7267.T","8316.T","8411.T"],
    "Hong Kong market (large liquid stocks)": ["0700.HK","9988.HK","0005.HK","0941.HK","1299.HK","3690.HK","9618.HK","1810.HK","0388.HK","2318.HK","0939.HK","1398.HK","0883.HK","0011.HK","0001.HK","0002.HK"],
    "UK market (large liquid stocks)": ["SHEL.L","AZN.L","HSBA.L","BP.L","ULVR.L","GSK.L","RIO.L","DGE.L","BATS.L","REL.L","LSEG.L","BARC.L","LLOY.L","VOD.L","NG.L","RR.L","GLEN.L","PRU.L","EXPN.L"],
    "Watchlist": []
}

# ----------------------------------------------------------------------------------------
# HEATMAP LAYOUT HELPERS  (sector tree-map in the style of TradingView's "Stock Heatmap")
# ----------------------------------------------------------------------------------------
# Industry (sector) classification used for the heatmap groups.
_HM_SECTOR_TEXT = {
    "Electronic technology": "AAPL NVDA AVGO AMD QCOM INTC MU AMAT LRCX KLAC ADI TXN CSCO MRVL ANET DELL HPQ WDC STX NXPI MCHP ON GLW APH KEYS TEL ZBRA GRMN TER SWKS MPWR HPE NTAP RTX LMT NOC GD BA LHX TDG HWM TXT SMCI SNDK FSLR ENPH 6861.T 8035.T RR.L AIR.PA AIR.DE SAF.PA IFX.DE 1810.HK",
    "Technology services": "MSFT GOOGL GOOG META ORCL CRM ADBE NOW INTU IBM ACN NFLX PLTR PANW CRWD SNPS CDNS ADSK WDAY FTNT UBER DDOG EA TTWO PTC FICO CTSH IT GDDY AKAM GEN ROP TYL APP TCS.NS INFY.NS HCLTECH.NS WIPRO.NS SAP.DE CAP.PA 0700.HK 1024.HK 9999.HK REA.AX SHOP.TO GIB-A.TO",
    "Health technology": "LLY JNJ ABBV MRK AMGN PFE BMY GILD TMO ABT DHR ISRG MDT SYK BSX VRTX REGN ZTS BDX EW A MRNA BIIB IDXX ALGN DXCM RMD WST MTD STE HOLX BAX ZBH GEHC PODD INCY TECH SUNPHARMA.NS AZN.L GSK.L SAN.PA EL.PA 4502.T CSL.AX",
    "Retail trade": "AMZN WMT COST HD LOW TJX TGT ROST EBAY ORLY AZO DG DLTR BBY TSCO ULTA KR ATD.TO 9988.HK 9618.HK WES.AX WOW.AX COL.AX ZAL.DE",
    "Finance": "BRK-B JPM V MA BAC WFC GS MS C AXP BLK SCHW SPGI MCO CB PGR MMC AON USB PNC TFC COF CME ICE MET PRU AIG ALL TRV BX KKR PYPL AMP BK STT NTRS FITB HBAN RF KEY MTB CFG AFL HIG L CINF TROW IVZ NDAQ MSCI COIN APO ARES HDFCBANK.NS ICICIBANK.NS SBIN.NS KOTAKBANK.NS AXISBANK.NS BAJFINANCE.NS LICI.NS HSBA.L BARC.L LLOY.L PRU.L LSEG.L ALV.DE MUV2.DE DBK.DE BNP.PA ACA.PA CS.PA 8306.T 8766.T 8316.T 8411.T 0005.HK 1299.HK 0388.HK 2318.HK 0939.HK 1398.HK 0011.HK CBA.AX NAB.AX WBC.AX ANZ.AX MQG.AX QBE.AX GMG.AX RY.TO TD.TO BNS.TO BMO.TO BAM.TO MFC.TO CM.TO",
    "Energy minerals": "XOM CVX COP EOG OXY PSX MPC VLO DVN FANG EQT CTRA APA TPL EXE RELIANCE.NS ONGC.NS COALINDIA.NS SHEL.L BP.L TTE.PA 0883.HK WDS.AX STO.AX CNQ.TO SU.TO",
    "Industrial services": "SLB BKR HAL KMI WMB OKE TRGP PWR EME LT.NS DG.PA ENB.TO TRP.TO",
    "Consumer non-durables": "PG KO PEP PM MO MDLZ CL KMB EL NKE MNST KDP GIS KHC HSY STZ LULU CAG SJM MKC TAP CLX CHD TSN DECK ITC.NS HINDUNILVR.NS ULVR.L DGE.L BATS.L ADS.DE HEN3.DE BEI.DE MC.PA OR.PA RMS.PA KER.PA BN.PA",
    "Consumer durables": "TSLA F GM LEN DHI PHM NVR APTV MARUTI.NS TATAMOTORS.NS TITAN.NS BMW.DE MBG.DE VOW3.DE 7203.T 7267.T 6758.T 7974.T 2015.HK",
    "Consumer services": "MCD SBUX DIS BKNG ABNB MAR HLT CMG YUM LVS WYNN RCL CCL NCLH DASH EXPE DRI MGM CZR DPZ FOXA LYV 6098.T 3690.HK ALL.AX VIV.PA",
    "Process industries": "LIN SHW APD ECL DD DOW CTVA LYB PPG IFF ALB CF MOS EMN IP PKG BALL AMCR ASIANPAINT.NS BAS.DE AI.PA 4063.T NTR.TO",
    "Producer manufacturing": "CAT GE HON DE EMR ETN MMM PH ITW CMI ROK GEV PCAR IR OTIS CARR TT JCI AME DOV XYL HUBB LII SIE.DE SU.PA 6501.T 6954.T 6367.T 0669.HK",
    "Transportation": "UPS FDX UNP CSX NSC DAL UAL LUV ODFL JBHT CHRW EXPD ADANIPORTS.NS DHL.DE CNR.TO CP.TO TCL.AX",
    "Utilities": "NEE DUK SO D AEP EXC SRE XEL PEG ED CEG VST WEC ETR EIX AEE DTE PPL FE CMS CNP ATO NRG AWK NTPC.NS POWERGRID.NS NG.L RWE.DE EOAN.DE ENGI.PA 0002.HK",
    "Communications": "T VZ TMUS CMCSA CHTR BHARTIARTL.NS VOD.L DTE.DE ORA.PA 9432.T 9433.T 9984.T 0941.HK TLS.AX",
    "Health services": "UNH ELV CI HUM CVS HCA CNC MOH DVA LH DGX UHS FRE.DE",
    "Distribution services": "MCK CAH COR GWW FAST SYY LKQ POOL ADANIENT.NS 8058.T",
    "Commercial services": "ADP PAYX GPN CTAS WM RSG CPRT VRSK EFX URI CPAY BR REL.L EXPN.L WCN.TO",
    "Non-energy minerals": "FCX NEM NUE STLD MLM VMC RIO.L GLEN.L AAL.L BHP.AX RIO.AX FMG.AX ULTRACEMCO.NS JSWSTEEL.NS TATASTEEL.NS ABX.TO FNV.TO",
}
HEATMAP_SECTOR_MAP = {}
for _sec, _syms in _HM_SECTOR_TEXT.items():
    for _s in _syms.split():
        HEATMAP_SECTOR_MAP[_s] = _sec
# Extra liquid US names so that the broad US lists populate every industry group (the original
# short lists only span about 11 industries).  Only the two universes named below use them.
HEATMAP_US_EXTRA = [s for s in HEATMAP_SECTOR_MAP if re.fullmatch(r"[A-Z]{1,5}(-[A-Z])?", s)]
HEATMAP_EXTENDED = {"S&P 500 (representative)", "US market (large liquid stocks)"}

# Yahoo industry / sector text  ->  heatmap industry (used for symbols not in the static map)
_HM_RULES = [
    ("semiconductor", "Electronic technology"), ("aerospace", "Electronic technology"),
    ("defense", "Electronic technology"), ("electronic", "Electronic technology"),
    ("computer hardware", "Electronic technology"), ("communication equipment", "Electronic technology"),
    ("consumer electronics", "Electronic technology"), ("scientific", "Electronic technology"),
    ("software", "Technology services"), ("information technology", "Technology services"),
    ("internet", "Technology services"), ("data processing", "Technology services"),
    ("electronic gaming", "Technology services"),
    ("drug", "Health technology"), ("biotech", "Health technology"), ("medical", "Health technology"),
    ("diagnostics", "Health technology"), ("pharma", "Health technology"),
    ("healthcare plan", "Health services"), ("health information", "Health services"),
    ("hospital", "Health services"), ("care facilities", "Health services"),
    ("bank", "Finance"), ("insurance", "Finance"), ("asset management", "Finance"),
    ("capital markets", "Finance"), ("credit", "Finance"), ("financial", "Finance"),
    ("reit", "Finance"), ("mortgage", "Finance"),
    ("oil & gas midstream", "Industrial services"), ("oil & gas equipment", "Industrial services"),
    ("engineering & construction", "Industrial services"),
    ("oil & gas", "Energy minerals"), ("coal", "Energy minerals"), ("uranium", "Energy minerals"),
    ("utilities", "Utilities"), ("telecom", "Communications"),
    ("airlines", "Transportation"), ("railroad", "Transportation"), ("trucking", "Transportation"),
    ("marine shipping", "Transportation"), ("freight", "Transportation"), ("airport", "Transportation"),
    ("auto manufacturers", "Consumer durables"), ("auto parts", "Consumer durables"),
    ("residential construction", "Consumer durables"), ("furnishings", "Consumer durables"),
    ("household", "Consumer non-durables"), ("beverages", "Consumer non-durables"),
    ("packaged foods", "Consumer non-durables"), ("tobacco", "Consumer non-durables"),
    ("apparel manufacturing", "Consumer non-durables"), ("luxury", "Consumer non-durables"),
    ("restaurants", "Consumer services"), ("lodging", "Consumer services"), ("resorts", "Consumer services"),
    ("entertainment", "Consumer services"), ("leisure", "Consumer services"), ("gambling", "Consumer services"),
    ("retail", "Retail trade"), ("department stores", "Retail trade"), ("grocery", "Retail trade"),
    ("chemicals", "Process industries"), ("specialty chemicals", "Process industries"),
    ("paper", "Process industries"), ("packaging", "Process industries"),
    ("steel", "Non-energy minerals"), ("gold", "Non-energy minerals"), ("copper", "Non-energy minerals"),
    ("aluminum", "Non-energy minerals"), ("building materials", "Non-energy minerals"),
    ("other industrial metals", "Non-energy minerals"), ("silver", "Non-energy minerals"),
    ("distribution", "Distribution services"), ("wholesale", "Distribution services"),
    ("staffing", "Commercial services"), ("consulting", "Commercial services"),
    ("security & protection", "Commercial services"), ("waste management", "Commercial services"),
    ("specialty business services", "Commercial services"), ("rental & leasing", "Commercial services"),
    ("machinery", "Producer manufacturing"), ("electrical equipment", "Producer manufacturing"),
    ("conglomerates", "Producer manufacturing"), ("tools & accessories", "Producer manufacturing"),
]
_HM_YSECTOR = {"technology": "Technology services", "healthcare": "Health technology",
               "financial services": "Finance", "consumer cyclical": "Retail trade",
               "consumer defensive": "Consumer non-durables", "industrials": "Producer manufacturing",
               "energy": "Energy minerals", "basic materials": "Process industries",
               "utilities": "Utilities", "real estate": "Finance", "communication services": "Communications"}


def _hm_classify(symbol, ysector="", yindustry="", static=True):
    """Heatmap industry for a symbol (static table first, then Yahoo industry / sector text)."""
    if static and symbol in HEATMAP_SECTOR_MAP:
        return HEATMAP_SECTOR_MAP[symbol]
    ind = (yindustry or "").lower()
    for key, sec in _HM_RULES:
        if key in ind:
            return sec
    return _HM_YSECTOR.get((ysector or "").lower(), HEATMAP_SECTOR_MAP.get(symbol, "Miscellaneous"))


def _hm_assign_weights(rows):
    """Tile weight = market cap; when unknown, estimate it from traded value (price x volume)."""
    ratios = [r["market_cap"] / r["dollar_vol"] for r in rows
              if r.get("market_cap") and r.get("dollar_vol")]
    k = float(np.median(ratios)) if ratios else 150.0
    for r in rows:
        w = r.get("market_cap") or ((r.get("dollar_vol") or 0.0) * k)
        r["weight"] = float(w) if w and w > 0 else 0.0
    pos = [r["weight"] for r in rows if r["weight"] > 0]
    floor = min(pos) if pos else 1.0
    for r in rows:
        if r["weight"] <= 0:
            r["weight"] = floor


_HM_STOPS = [(-3.0, (242, 54, 69)), (-2.0, (190, 40, 55)), (-1.0, (125, 30, 42)), (0.0, (42, 46, 57)),
             (1.0, (28, 92, 64)), (2.0, (10, 130, 70)), (3.0, (8, 160, 84))]


def _hm_color(pct):
    """TradingView-like diverging colour: red below zero, dark grey at zero, green above."""
    p = max(-3.0, min(3.0, float(pct)))
    for (p0, c0), (p1, c1) in zip(_HM_STOPS, _HM_STOPS[1:]):
        if p <= p1:
            t = (p - p0) / (p1 - p0)
            return "#%02x%02x%02x" % tuple(int(c0[i] + (c1[i] - c0[i]) * t) for i in range(3))
    return "#08a054"


_HM_LOGO_COLORS = ["#2f6fdf", "#7b4bd6", "#c78a12", "#2a9d57", "#d6453d", "#0e9aa7",
                   "#c2561a", "#8e3fc4", "#0f766e", "#b83280", "#52606d", "#1d4ed8"]


def _squarify(sizes, x, y, w, h):
    """Squarified tree-map. `sizes` must be positive and sorted in descending order.
    Returns one (x, y, w, h) rectangle per size, filling the given area."""
    n = len(sizes)
    out = []
    total = float(sum(sizes))
    if n == 0:
        return out
    if total <= 0 or w <= 0 or h <= 0:
        return [(x, y, 0.0, 0.0)] * n
    areas = [s * (w * h) / total for s in sizes]

    def worst(row, side):
        s = sum(row)
        return max(side * side * max(row) / (s * s), (s * s) / (side * side * min(row)))

    i = 0
    while i < n:
        if w <= 1e-9 or h <= 1e-9:
            out.extend([(x, y, 0.0, 0.0)] * (n - i))
            break
        side = min(w, h)
        row = [areas[i]]
        j = i + 1
        while j < n and worst(row + [areas[j]], side) <= worst(row, side):
            row.append(areas[j])
            j += 1
        s = sum(row)
        if w >= h:                       # lay the row out as a column on the left
            rw = s / h
            yy = y
            for a in row:
                rh = a / rw
                out.append((x, yy, rw, rh))
                yy += rh
            x += rw
            w -= rw
        else:                            # lay the row out along the top
            rh = s / w
            xx = x
            for a in row:
                rw2 = a / rh
                out.append((xx, y, rw2, rh))
                xx += rw2
            y += rh
            h -= rh
        i = j
    return out



# ==============================================================================
# CATEGORY 10 :: MAIN APPLICATION CLASS (Terminal)
# ==============================================================================
class Terminal(tk.Tk):

    # ==============================================================================
    # CATEGORY 10.1 :: INITIALISATION & STATE
    # ==============================================================================
    def __init__(self):
        super().__init__()
        self.title("KRONOS TERMINAL  |  Foundation-model market forecasting")
        self.geometry("1580x940")
        self.minsize(1200, 720)
        self.configure(bg=BG)
        try:
            self.iconbitmap(os.path.join(APP_DIR, "kronos.ico"))
        except Exception:
            pass

        self.cfg = load_config()
        self.ui_q = queue.Queue()
        self.symbol = None
        self.df = None
        self.df_interval = "1d"
        self.quote = None
        self.fc = None
        self.meta = {}
        self.info = {}
        self.news_links = {}
        self.news_rows = []
        self.news_loading = False
        self.axp = None
        self.axv = None
        self._pan = None
        self._load_id = 0
        self._lows = np.array([])
        self._highs = np.array([])
        self._vols = np.array([])
        self.all_times = []
        self.total_len = 0
        self._tfmt = "%d %b %y"
        self.predictors = {}
        self._kronos = None
        self.kronos_dir = find_kronos_dir(self.cfg)
        self.watch = [s for s in self.cfg.get("watch", DEFAULT_WATCH) if isinstance(s, str)] or list(DEFAULT_WATCH)
        self.wl_quotes = {}
        self.world_quotes = {}
        self.world_loaded = False
        self._wl_busy = False
        self._world_busy = False
        self._fc_busy = False
        self._last_wl = 0.0
        self._last_world = 0.0
        self.cmd_hist = []
        self.hist_pos = 0
        # --- add-on state (watchlist reorder, tooltip, live panels, prediction import)
        self.imp_df = None
        self.imp_name = ""
        self._imp_m = None
        self._imp_key = None
        self._view = "LIVE"
        self._view_btns = {}
        self._live_stats = {}
        self._live_bars = None
        self._live_time = None
        self._live_busy = None
        self._tip = None
        self._tip_txt = None
        self._tip_vis = False
        self._ind_cache = None
        self._wl_drag_iid = None
        self._wl_dirty = False
        # Debounced pane-size persistence callback; initialize before any sash events fire.
        self._pane_save_after = None
        self._paned = None

        interval = self.cfg.get("interval", "1d")
        if interval not in INTERVAL_PERIODS:
            interval = "1d"
        period = self.cfg.get("period", DEFAULT_PERIOD[interval])
        if period not in INTERVAL_PERIODS[interval]:
            period = DEFAULT_PERIOD[interval]
        self.var_int = tk.StringVar(self, interval)
        self.var_per = tk.StringVar(self, period)
        self.var_type = tk.StringVar(self, "Candles")
        self.var_sma20 = tk.BooleanVar(self, True)
        self.var_sma50 = tk.BooleanVar(self, True)
        self.var_sma200 = tk.BooleanVar(self, False)
        self.var_bb = tk.BooleanVar(self, False)
        self.var_vol = tk.BooleanVar(self, True)

        model = self.cfg.get("model", "Kronos-small")
        self.var_model = tk.StringVar(self, model if model in MODELS else "Kronos-small")
        self.var_device = tk.StringVar(self, "auto")
        self.var_look = tk.IntVar(self, 400)
        self.var_hor = tk.IntVar(self, 60)
        self.var_T = tk.DoubleVar(self, 1.0)
        self.var_topp = tk.DoubleVar(self, 0.9)
        self.var_paths = tk.IntVar(self, 5)
        self.var_bt = tk.BooleanVar(self, False)

        self._build_style()
        self._build_header()
        self._build_fkeys()
        self._build_body()
        self._build_status()
        self._bind_keys()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(50, self._pump)
        self.after(1000, self._tick)
        self.after(250, self._startup)
        self.after(3000, self._live_loop)


    # ==============================================================================
    # CATEGORY 10.2 :: STYLING & WIDGET FACTORIES
    # ==============================================================================
    # ------------------------------------------------------------------ styling / layout
    def _build_style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", background=BG, foreground=AMBER, font=(FONT, 10))
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=WHITE,
                     rowheight=21, borderwidth=0, font=(FONT, 10))
        st.configure("Treeview.Heading", background="#1E1E1E", foreground=AMBER, relief="flat",
                     font=(FONT, 9, "bold"))
        st.map("Treeview", background=[("selected", "#4A3200")], foreground=[("selected", AMBER)])
        st.map("Treeview.Heading", background=[("active", "#2A2A2A")])
        st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(2, 4, 2, 0))
        st.configure("TNotebook.Tab", background="#1A1A1A", foreground=DIM, padding=(14, 5), font=(FONT, 10, "bold"))
        st.map("TNotebook.Tab", background=[("selected", ORANGE)], foreground=[("selected", "#000000")])
        st.configure("TCombobox", fieldbackground=EDIT, background=EDIT, foreground=AMBER,
                     arrowcolor=AMBER, bordercolor="#333333", lightcolor=EDIT, darkcolor=EDIT)
        st.map("TCombobox", fieldbackground=[("readonly", EDIT)], foreground=[("readonly", AMBER)],
               selectbackground=[("readonly", EDIT)], selectforeground=[("readonly", AMBER)])
        st.configure("Vertical.TScrollbar", background="#222222", troughcolor=BG, arrowcolor=AMBER,
                     bordercolor=BG, lightcolor="#222222", darkcolor="#222222")
        self.option_add("*TCombobox*Listbox.background", EDIT)
        self.option_add("*TCombobox*Listbox.foreground", AMBER)
        self.option_add("*TCombobox*Listbox.selectBackground", ORANGE)
        self.option_add("*TCombobox*Listbox.selectForeground", "#000000")
        self.option_add("*TCombobox*Listbox.font", (FONT, 10))

    def _label(self, parent, text, fg=DIM, **kw):
        return tk.Label(parent, text=text, bg=kw.pop("bg", BG), fg=fg, font=kw.pop("font", (FONT, 9)), **kw)

    def _button(self, parent, text, cmd, bg="#262626", fg=AMBER, **kw):
        return tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=ORANGE,
                         activeforeground="#000000", relief="flat", bd=0, padx=10, pady=3,
                         font=kw.pop("font", (FONT, 9, "bold")), cursor="hand2", **kw)

    def _check(self, parent, text, var, cmd=None):
        return tk.Checkbutton(parent, text=text, variable=var, command=cmd, bg=BG, fg=AMBER,
                              selectcolor="#222222", activebackground=BG, activeforeground=ORANGE,
                              highlightthickness=0, bd=0, font=(FONT, 9))

    def _spin(self, parent, var, lo, hi, inc, width=7, fmt=None):
        kw = dict(textvariable=var, from_=lo, to=hi, increment=inc, width=width, bg=EDIT, fg=AMBER,
                  insertbackground=AMBER, buttonbackground="#2A2A2A", relief="flat", font=(FONT, 10),
                  highlightthickness=0)
        if fmt:
            kw["format"] = fmt
        return tk.Spinbox(parent, **kw)


    # ==============================================================================
    # CATEGORY 10.3 :: TOP RIBBONS (command bar & function-key bar)
    # ==============================================================================
    def _build_header(self):
        hdr = tk.Frame(self, bg=BG)
        hdr.pack(fill="x")
        tk.Label(hdr, text=" KRONOS ", bg=ORANGE, fg="#000000", font=(FONT, 13, "bold")).pack(side="left", padx=(6, 6), pady=5)
        tk.Label(hdr, text="CMD>", bg=BG, fg=AMBER, font=(FONT, 12, "bold")).pack(side="left")
        self.cmd = tk.Entry(hdr, width=52, bg=EDIT, fg=AMBER, insertbackground=AMBER, relief="flat",
                            font=(FONT, 13, "bold"), highlightthickness=1, highlightbackground="#333333",
                            highlightcolor=ORANGE)
        self.cmd.pack(side="left", padx=8, pady=5, ipady=3)
        self.cmd.bind("<Return>", self._on_cmd_enter)
        self.cmd.bind("<Up>", lambda e: self._hist_nav(-1))
        self.cmd.bind("<Down>", lambda e: self._hist_nav(1))
        self._button(hdr, "GO", lambda: self._on_cmd_enter(None), bg=ORANGE, fg="#000000").pack(side="left")
        self.lbl_clock = tk.Label(hdr, text="", bg=BG, fg=WHITE, font=(FONT, 10), justify="right")
        self.lbl_clock.pack(side="right", padx=10)

    def _build_fkeys(self):
        bar = tk.Frame(self, bg="#111111")
        bar.pack(fill="x")
        keys = [("F1 HELP", lambda: self.show_tab("HELP")),
                ("F2 CHART", lambda: self.show_tab("GP")),
                ("F3 WORLD", self.open_world),
                ("F4 REFRESH", self.refresh_all),
                ("F5 SEARCH", lambda: self.show_tab("SECF")),
                ("HEATMAP ▼", self.open_heatmap_menu),
                ("INFLATION MAP", lambda: self.show_tab("ECON"))]
        for text, cmd in keys:
            tk.Button(bar, text=text, command=cmd, bg="#111111", fg=AMBER, activebackground=ORANGE,
                      activeforeground="#000000", relief="flat", bd=0, padx=12, pady=3,
                      font=(FONT, 9, "bold"), cursor="hand2").pack(side="left", padx=1)


    # ==============================================================================
    # CATEGORY 10.4 :: MAIN BODY (left / centre / right panels)
    # ==============================================================================
    def _build_body(self):
        pw = tk.PanedWindow(self, orient="horizontal", bg=BG, sashwidth=5, sashrelief="flat", bd=0)
        pw.pack(fill="both", expand=True)
        self._paned = pw
        left = tk.Frame(pw, bg=BG)
        center = tk.Frame(pw, bg=BG)
        right = tk.Frame(pw, bg=BG)
        pw.add(left, minsize=190, width=int(self.cfg.get("pane_left_width", 290)))
        pw.add(center, minsize=420, stretch="always")
        pw.add(right, minsize=150, width=RIGHT_PANE_WIDTH)
        self._build_left(left)
        self._build_center(center)
        self._build_right(self._make_scrollable(right))
        self.bind("<ButtonRelease-1>", self._schedule_save_pane_sizes, add="+")
        self.after(700, self._restore_pane_sizes)

    def _make_scrollable(self, outer):
        """Wrap a panel in a canvas with auto-hiding scrollbars; returns the inner frame to build into."""
        outer.grid_rowconfigure(0, weight=1)
        outer.grid_columnconfigure(0, weight=1)
        ttk.Style(self).configure("Horizontal.TScrollbar", background="#222222", troughcolor=BG,
                                  arrowcolor=AMBER, bordercolor=BG, lightcolor="#222222", darkcolor="#222222")
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0, bd=0)
        vbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        hbar = ttk.Scrollbar(outer, orient="horizontal", command=canvas.xview)
        canvas.grid(row=0, column=0, sticky="nsew")
        inner = tk.Frame(canvas, bg=BG)
        win = canvas.create_window(0, 0, window=inner, anchor="nw")

        def auto(bar, kw):
            def setter(lo, hi):
                bar.set(lo, hi)
                if float(lo) <= 0.0 and float(hi) >= 1.0:
                    bar.grid_remove()
                else:
                    bar.grid(**kw)
            return setter

        canvas.configure(yscrollcommand=auto(vbar, dict(row=0, column=1, sticky="ns")),
                         xscrollcommand=auto(hbar, dict(row=1, column=0, sticky="ew")))

        def fit(_e=None):
            cw, ch = canvas.winfo_width(), canvas.winfo_height()
            w, h = max(cw, inner.winfo_reqwidth()), max(ch, inner.winfo_reqheight())
            canvas.itemconfigure(win, width=w, height=h)
            canvas.configure(scrollregion=(0, 0, w, h))

        canvas.bind("<Configure>", fit)
        inner.bind("<Configure>", fit)
        return inner

    def _tree(self, parent, columns, widths, anchors=None, height=10):
        wrap = tk.Frame(parent, bg=BG)
        tree = ttk.Treeview(wrap, columns=[c[0] for c in columns], show="headings", height=height, selectmode="browse")
        for i, (cid, title) in enumerate(columns):
            tree.heading(cid, text=title)
            tree.column(cid, width=widths[i], anchor=(anchors[i] if anchors else "w"), stretch=True)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.tag_configure("up", foreground=GREEN)
        tree.tag_configure("dn", foreground=RED)
        tree.tag_configure("flat", foreground=WHITE)
        tree.tag_configure("cat", foreground=ORANGE, font=(FONT, 10, "bold"))
        return wrap, tree

    def _build_left(self, parent):
        self._label(parent, " WATCHLIST", fg=ORANGE, font=(FONT, 11, "bold"), anchor="w").pack(fill="x", pady=(6, 2))
        wrap, self.tree_wl = self._tree(parent, [("sym", "SYMBOL"), ("last", "LAST"), ("chg", "CHG"), ("pct", "%CHG")],
                                        [95, 80, 65, 65], ["w", "e", "e", "e"], height=24)
        wrap.pack(fill="both", expand=True, padx=2)
        self.tree_wl.bind("<Double-1>", lambda e: self._tree_open(self.tree_wl, e))
        self.tree_wl.bind("<Return>", lambda e: self._tree_open(self.tree_wl, None))
        self.tree_wl.bind("<Delete>", lambda e: self.del_watch())
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=4, padx=2)
        self._button(row, "+ ADD", self.add_watch).pack(side="left", padx=1)
        self._button(row, "- DEL", self.del_watch).pack(side="left", padx=1)
        self._button(row, "REFRESH", self.refresh_watchlist).pack(side="left", padx=1)
        row2 = tk.Frame(parent, bg=BG)
        row2.pack(fill="x", pady=(0, 4), padx=2)
        self._button(row2, "UP", lambda: self.wl_move(-1)).pack(side="left", padx=1)
        self._button(row2, "DOWN", lambda: self.wl_move(1)).pack(side="left", padx=1)
        self._label(row2, " drag rows to reorder").pack(side="left", padx=4)
        self.tree_wl.bind("<ButtonPress-1>", self._wl_press, add="+")
        self.tree_wl.bind("<B1-Motion>", self._wl_drag, add="+")
        self.tree_wl.bind("<ButtonRelease-1>", self._wl_release, add="+")
        self.tree_wl.bind("<Alt-Up>", lambda e: self.wl_move(-1))
        self.tree_wl.bind("<Alt-Down>", lambda e: self.wl_move(1))
        self.lbl_wl_time = self._label(parent, "", anchor="w")
        self.lbl_wl_time.pack(fill="x", padx=4)
        self._render_watch()

    def _build_center(self, parent):
        self.nb = ttk.Notebook(parent)
        self.nb.pack(fill="both", expand=True)
        self.tabs = {}
        for key, title in (("GP", "GP  CHART"), ("WEI", "WEI  WORLD"), ("SECF", "SECF  SEARCH"),
                           ("NEWS", "N  NEWS"), ("HEATMAP", "HEATMAP"), ("ECON", "INFLATION MAP"), ("VOL", "VOLATILITY"), ("DES", "DES  INFO"), ("HELP", "HELP")):
            f = tk.Frame(self.nb, bg=BG)
            self.nb.add(f, text=title)
            self.tabs[key] = f
        self._build_chart_tab(self.tabs["GP"])
        self._build_world_tab(self.tabs["WEI"])
        self._build_search_tab(self.tabs["SECF"])
        self._build_news_tab(self.tabs["NEWS"])
        self._build_heatmap_tab(self.tabs["HEATMAP"])
        self._build_inflation_map_tab(self.tabs["ECON"])
        self._build_volatility_tab(self.tabs["VOL"])
        self._build_des_tab(self.tabs["DES"])
        self._build_help_tab(self.tabs["HELP"])
        # Bottom ribbon: hide the HEATMAP, INFLATION MAP and HELP tabs from the tab strip.
        for _hidden_key in ("HEATMAP", "ECON", "HELP"):
            self.nb.hide(self.tabs[_hidden_key])


    # ==============================================================================
    # CATEGORY 10.5 :: CENTRE TABS - chart, world, search, news
    # ==============================================================================
    def _build_chart_tab(self, f):
        r1 = tk.Frame(f, bg=BG)
        r1.pack(fill="x", padx=6, pady=(6, 0))
        self._label(r1, "INTERVAL").pack(side="left")
        self.cb_int = ttk.Combobox(r1, values=list(INTERVAL_PERIODS), width=5, state="readonly", textvariable=self.var_int)
        self.cb_int.pack(side="left", padx=(3, 10))
        self.cb_int.bind("<<ComboboxSelected>>", self._on_interval)
        self._label(r1, "PERIOD").pack(side="left")
        self.cb_per = ttk.Combobox(r1, values=INTERVAL_PERIODS[self.var_int.get()], width=5, state="readonly",
                                   textvariable=self.var_per)
        self.cb_per.pack(side="left", padx=(3, 10))
        self.cb_per.bind("<<ComboboxSelected>>", lambda e: self.reload())
        self._label(r1, "TYPE").pack(side="left")
        cb = ttk.Combobox(r1, values=["Candles", "Line", "Area"], width=8, state="readonly", textvariable=self.var_type)
        cb.pack(side="left", padx=(3, 10))
        cb.bind("<<ComboboxSelected>>", lambda e: self.redraw())
        self._button(r1, "RELOAD", self.reload).pack(side="left", padx=2)
        self._button(r1, "RESET VIEW", self.reset_view).pack(side="left", padx=2)
        self._button(r1, "SHOW ALL", self.show_all).pack(side="left", padx=2)
        self._button(r1, "SAVE PNG", self.save_png).pack(side="left", padx=2)
        self._button(r1, "+ WATCHLIST", self.add_watch).pack(side="left", padx=2)
        r2 = tk.Frame(f, bg=BG)
        r2.pack(fill="x", padx=6, pady=(2, 0))
        self._label(r2, "OVERLAYS").pack(side="left", padx=(0, 6))
        for text, var in (("SMA20", self.var_sma20), ("SMA50", self.var_sma50), ("SMA200", self.var_sma200),
                          ("BOLLINGER", self.var_bb), ("VOLUME", self.var_vol)):
            self._check(r2, text, var, self.redraw).pack(side="left", padx=4)
        self._button(r2, "IMPORT CSV", self.import_prediction).pack(side="left", padx=(14, 2))
        self._button(r2, "CLEAR IMPORT", self.clear_import).pack(side="left", padx=2)
        self.lbl_read = tk.Label(f, text=" ", bg=BG, fg=WHITE, font=(FONT, 10), anchor="w")
        self.lbl_read.pack(fill="x", padx=8, pady=(4, 0))
        self.fig = Figure(figsize=(8, 5), dpi=100, facecolor=BG)
        self.canvas = FigureCanvasTkAgg(self.fig, master=f)
        self.canvas.get_tk_widget().configure(bg=BG, highlightthickness=0)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=2, pady=2)
        self.canvas.mpl_connect("scroll_event", self._on_scroll)
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("button_release_event", self._on_release)
        self.canvas.mpl_connect("motion_notify_event", self._on_move)
        self.canvas.mpl_connect("motion_notify_event", self._tip_on_move)
        self.canvas.mpl_connect("figure_leave_event", lambda e: self._tip_hide())
        self.canvas.get_tk_widget().bind("<Leave>", lambda e: self._tip_hide())
        self.draw_chart()

    def _build_world_tab(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=6, pady=6)
        self._label(top, "WORLD MARKETS MONITOR", fg=ORANGE, font=(FONT, 11, "bold")).pack(side="left")
        self._button(top, "REFRESH", self.refresh_world).pack(side="left", padx=12)
        self.lbl_world_time = self._label(top, "double-click a row to open its chart")
        self.lbl_world_time.pack(side="left", padx=6)
        wrap, self.tree_world = self._tree(f, [("name", "NAME"), ("sym", "SYMBOL"), ("last", "LAST"),
                                               ("chg", "CHG"), ("pct", "%CHG")],
                                           [260, 120, 110, 90, 80], ["w", "w", "e", "e", "e"], height=30)
        wrap.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self.tree_world.bind("<Double-1>", lambda e: self._tree_open(self.tree_world, e))
        self.tree_world.bind("<Return>", lambda e: self._tree_open(self.tree_world, None))
        for cat, items in WORLD:
            self.tree_world.insert("", "end", iid="cat:" + cat.replace(" ", "_"), values=(cat, "", "", "", ""), tags=("cat",))
            for name, sym in items:
                self.tree_world.insert("", "end", iid=sym, values=(name, sym, "--", "", ""), tags=("flat",))

    def _build_search_tab(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=6, pady=6)
        self._label(top, "SECURITY FINDER", fg=ORANGE, font=(FONT, 11, "bold")).pack(side="left")
        self.ent_search = tk.Entry(top, width=34, bg=EDIT, fg=AMBER, insertbackground=AMBER, relief="flat",
                                   font=(FONT, 12), highlightthickness=1, highlightbackground="#333333",
                                   highlightcolor=ORANGE)
        self.ent_search.pack(side="left", padx=10, ipady=2)
        self.ent_search.bind("<Return>", lambda e: self.search(self.ent_search.get()))
        self._button(top, "SEARCH", lambda: self.search(self.ent_search.get())).pack(side="left")
        wrap, self.tree_sr = self._tree(f, [("sym", "SYMBOL"), ("name", "NAME"), ("type", "TYPE"), ("exch", "EXCHANGE")],
                                        [120, 380, 90, 160], ["w", "w", "w", "w"], height=12)
        wrap.pack(fill="x", padx=4)
        self.tree_sr.bind("<Double-1>", lambda e: self._tree_open(self.tree_sr, e))
        self.tree_sr.bind("<Return>", lambda e: self._tree_open(self.tree_sr, None))
        g = tk.Text(f, bg=PANEL, fg=WHITE, font=(FONT, 10), relief="flat", wrap="none", height=18, bd=0)
        g.pack(fill="both", expand=True, padx=4, pady=6)
        g.insert("1.0", SUFFIX_GUIDE)
        g.configure(state="disabled")

    def _build_news_tab(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=6, pady=6)
        self.lbl_news_title = self._label(top, "COMPANY NEWS", fg=ORANGE, font=(FONT, 11, "bold"))
        self.lbl_news_title.pack(side="left")
        self._label(top, "Google News RSS + GDELT | double-click a headline to open in browser").pack(side="left", padx=12)
        self._button(top, "REFRESH NEWS", self.refresh_company_news, bg=ORANGE, fg="#000000").pack(side="right", padx=4)
        wrap, self.tree_news = self._tree(f, [("time", "DATE / TIME"), ("src", "SOURCE"), ("title", "HEADLINE")],
                                          [210, 190, 850], ["w", "w", "w"], height=24)
        wrap.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self.tree_news.bind("<Double-1>", self._open_news)
        self.news_reader = None
        self.news_reader_frame = None
        self.news_summary = None


    # ==============================================================================
    # CATEGORY 10.6 :: HEATMAP TAB
    # ==============================================================================
    def _build_heatmap_tab(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=8, pady=7)
        self.lbl_heatmap_title = self._label(top, "STOCKS HEATMAP - choose a market or index", fg=ORANGE, font=(FONT, 11, "bold"))
        self.lbl_heatmap_title.pack(side="left", fill="x", expand=True)
        self._button(top, "SELECT MARKET / INDEX", self.open_heatmap_menu, bg=ORANGE, fg="#000000").pack(side="left", padx=4)
        self._button(top, "REFRESH", lambda: self.load_heatmap(getattr(self, "heatmap_universe_name", "S&P 500 (representative)"))).pack(side="left", padx=4)
        self.lbl_heatmap_sub = self._label(f, "Tile colour = daily change. Double-click a tile to open its chart. Data via Yahoo Finance; values may be delayed.", anchor="w")
        self.lbl_heatmap_sub.pack(fill="x", padx=10, pady=(0, 5))
        self.heatmap_canvas = tk.Canvas(f, bg="#080808", highlightthickness=1, highlightbackground="#333333")
        self.heatmap_canvas.pack(fill="both", expand=True, padx=7, pady=(0, 7))
        self.heatmap_canvas.bind("<Configure>", lambda e: self._draw_heatmap(getattr(self, "heatmap_rows", [])))
        self.heatmap_canvas.bind("<Double-Button-1>", self._heatmap_double_click)
        self.heatmap_canvas.bind("<Motion>", self._heatmap_motion)
        self.heatmap_canvas.bind("<Leave>", self._heatmap_leave)
        self.heatmap_rows = []
        self.heatmap_universe_name = "S&P 500 (representative)"

    def open_heatmap_menu(self):
        menu = tk.Menu(self, tearoff=0, bg="#171717", fg=AMBER, activebackground=ORANGE, activeforeground="#000000")
        markets = tk.Menu(menu, tearoff=0, bg="#171717", fg=AMBER, activebackground=ORANGE, activeforeground="#000000")
        indexes = tk.Menu(menu, tearoff=0, bg="#171717", fg=AMBER, activebackground=ORANGE, activeforeground="#000000")
        market_names = ["US market (large liquid stocks)", "India NSE (large liquid stocks)", "Japan market (large liquid stocks)", "Hong Kong market (large liquid stocks)", "UK market (large liquid stocks)", "Watchlist"]
        index_names = ["S&P 500 (representative)", "NASDAQ 100 (representative)", "Dow Jones 30 (representative)", "NIFTY 50 (representative)", "FTSE 100 (representative)", "DAX 40 (representative)", "CAC 40 (representative)", "Nikkei 225 (representative)", "Hang Seng (representative)", "ASX 200 (representative)", "TSX 60 (representative)"]
        for name in market_names:
            markets.add_command(label=name, command=lambda n=name: self.load_heatmap(n))
        for name in index_names:
            indexes.add_command(label=name, command=lambda n=name: self.load_heatmap(n))
        menu.add_cascade(label="STOCK MARKETS", menu=markets)
        menu.add_cascade(label="INDICES", menu=indexes)
        try:
            x, y = self.winfo_pointerxy()
            menu.tk_popup(x, y)
        finally:
            try: menu.grab_release()
            except Exception: pass

    def load_heatmap(self, universe_name):
        symbols = list(self.watch) if universe_name == "Watchlist" else list(HEATMAP_UNIVERSES.get(universe_name, []))
        if universe_name in HEATMAP_EXTENDED:
            symbols += HEATMAP_US_EXTRA          # broad US lists: add liquid names so every industry is populated
        symbols = list(dict.fromkeys(s for s in symbols if s))
        if not symbols:
            messagebox.showinfo(APP_NAME, "This heatmap has no symbols yet. Add stocks to your Kronos watchlist first.")
            return
        self.heatmap_universe_name = universe_name
        self.show_tab("HEATMAP")
        self.lbl_heatmap_title.config(text=f"STOCKS HEATMAP - {universe_name} (loading...) ")
        self.lbl_heatmap_sub.config(text=f"Fetching daily prices for {len(symbols)} symbols. Double-click a tile to open its chart.")
        cache = self.__dict__.setdefault("_hm_info_cache", {})

        def job():
            data = yf.download(tickers=symbols, period="5d", interval="1d", auto_adjust=True, group_by="ticker",
                               progress=False, threads=True, timeout=20)
            rows = []
            if data is None or data.empty:
                return rows
            multi = isinstance(data.columns, pd.MultiIndex)
            for sym in symbols:
                try:
                    if multi:
                        if sym not in data.columns.get_level_values(0):
                            continue
                        sub = data[sym]
                    else:
                        sub = data
                    close = sub["Close"].dropna()
                    vol = sub["Volume"].dropna() if "Volume" in sub.columns else None
                    if len(close) >= 2:
                        last, prev = float(close.iloc[-1]), float(close.iloc[-2])
                        if prev:
                            info = cache.get(sym, {})
                            dvol = last * float(vol.tail(5).mean()) if (vol is not None and len(vol)) else None
                            rows.append({"symbol": sym, "last": last, "change": (last / prev - 1.0) * 100.0,
                                         "market_cap": info.get("cap"), "company": info.get("name") or sym,
                                         "logo_url": "", "dollar_vol": dvol,
                                         "sector": HEATMAP_SECTOR_MAP.get(sym) or info.get("sector") or "Miscellaneous"})
                except Exception:
                    continue
            _hm_assign_weights(rows)
            return rows

        def enrich(todo):
            # Market cap / company name / industry for every tile, fetched in parallel and cached.
            def one(sym):
                out = {"done": True}
                try:
                    inf = yf.Ticker(sym).get_info() or {}
                    out["cap"] = inf.get("marketCap")
                    out["name"] = inf.get("shortName") or inf.get("longName")
                    out["sector"] = _hm_classify(sym, inf.get("sector", ""), inf.get("industry", ""), static=False)
                except Exception:
                    pass
                if not out.get("cap"):
                    try:
                        out["cap"] = float(yf.Ticker(sym).fast_info["market_cap"])
                    except Exception:
                        pass
                return sym, out
            with ThreadPoolExecutor(max_workers=8) as ex:
                for sym, out in ex.map(one, todo):
                    cache[sym] = out
            return len(todo)

        def enrich_ok(_n):
            if self.heatmap_universe_name != universe_name or not self.heatmap_rows:
                return
            for r in self.heatmap_rows:
                info = cache.get(r["symbol"], {})
                if info.get("cap"):
                    r["market_cap"] = info["cap"]
                if info.get("name"):
                    r["company"] = info["name"]
                if r["symbol"] not in HEATMAP_SECTOR_MAP and info.get("sector"):
                    r["sector"] = info["sector"]
            _hm_assign_weights(self.heatmap_rows)
            nsec = len({r["sector"] for r in self.heatmap_rows})
            self.lbl_heatmap_title.config(
                text=f"STOCKS HEATMAP - {universe_name} ({len(self.heatmap_rows)} symbols, {nsec} industries)")
            self._draw_heatmap(self.heatmap_rows)

        def ok(rows):
            self.heatmap_rows = rows
            nsec = len({r["sector"] for r in rows})
            self.lbl_heatmap_title.config(text=f"STOCKS HEATMAP - {universe_name} ({len(rows)} symbols, {nsec} industries)")
            self.lbl_heatmap_sub.config(text="Tile size = market cap | colour = 1-day % change (green up, red down) | "
                                             "double-click a tile to open its chart | Yahoo Finance data may be delayed")
            self._draw_heatmap(rows)
            self.set_status(f"Heatmap loaded: {len(rows)} of {len(symbols)} symbols, {nsec} industries, for {universe_name}.",
                            "ok" if rows else "err")
            todo = [r["symbol"] for r in rows if not cache.get(r["symbol"], {}).get("done")]
            if todo:
                self.run_bg(lambda: enrich(todo), enrich_ok, lambda e, tb: print(tb))

        def err(e, tb):
            print(tb)
            self.lbl_heatmap_title.config(text=f"STOCKS HEATMAP - {universe_name} (load failed)")
            self.set_status(f"Heatmap failed: {e}", "err")
        self.run_bg(job, ok, err)

    def _hm_logo(self, c, base, cx, cy, r, tag, symtag, sc):
        color = _HM_LOGO_COLORS[sum(map(ord, base)) % len(_HM_LOGO_COLORS)]
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline="#0b0b0b", width=1, tags=(tag, symtag))
        if r >= 7:
            fs = int(max(6, min(14, r * 0.95 / sc)))
            c.create_text(cx, cy, text=re.sub(r"[^A-Za-z0-9]", "", base)[:2].upper(), fill="#FFFFFF",
                          font=(FONT, fs, "bold"), tags=(tag, symtag))

    def _hm_tile(self, c, item, x1, y1, x2, y2, serial, sc):
        tw, th = x2 - x1, y2 - y1
        if tw < 1.5 or th < 1.5:
            return
        pct, sym = item["change"], item["symbol"]
        tag, symtag = f"tile_{serial}", f"sym:{sym}"
        rect = c.create_rectangle(x1, y1, x2, y2, fill=_hm_color(pct), outline="#111111", width=1, tags=(tag, symtag))
        self._heatmap_tile_boxes.append((x1, y1, x2, y2, item, rect))
        base = re.sub(r"\.(NS|BO|L|DE|PA|T|HK|AX|TO|SS|SZ|KS|KQ|MI|AS|SW|MC|SA|MX|TW|SI|KL|JK|BK|PS|NZ)$", "", sym).replace("-", ".")
        pct_txt = f"{pct:+.2f}%"
        m = min(tw, th)
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        cw = lambda fs: 0.56 * fs * sc            # approx. character width in pixels
        lh = lambda fs: 1.32 * fs * sc            # approx. line height in pixels
        if tw >= 62 and th >= 58:                 # large tile: logo + ticker + change
            fs = int(max(8, min(22, m / (6.4 * sc))))
            fs = int(max(7, min(fs, (tw - 8) / (cw(1) * max(1, len(base))))))
            fp = max(7, int(fs * 0.9))
            r = max(9, min(26, m * 0.13))
            total = 2 * r + 5 + lh(fs) + lh(fp)
            while total > th - 4 and r > 6:
                r -= 1
                total = 2 * r + 5 + lh(fs) + lh(fp)
            y0 = cy - total / 2
            self._hm_logo(c, base, cx, y0 + r, r, tag, symtag, sc)
            c.create_text(cx, y0 + 2 * r + 5 + lh(fs) / 2, text=base, fill="#FFFFFF", font=(FONT, fs, "bold"), tags=(tag, symtag))
            c.create_text(cx, y0 + 2 * r + 5 + lh(fs) + lh(fp) / 2, text=pct_txt, fill="#FFFFFF", font=(FONT, fp), tags=(tag, symtag))
        elif tw >= 36 and th >= 38:               # medium tile: small logo + ticker + change
            fs = 7
            fit = int((tw - 4) / (cw(1) * max(1, len(base))))
            fs = max(0, min(fs, fit))
            r = max(5, min(9, m * 0.17))
            if fs >= 6 and th >= 2 * r + lh(fs) * 2 + 6:
                total = 2 * r + 3 + lh(fs) * 2
                y0 = cy - total / 2
                self._hm_logo(c, base, cx, y0 + r, r, tag, symtag, sc)
                c.create_text(cx, y0 + 2 * r + 3 + lh(fs) / 2, text=base, fill="#FFFFFF", font=(FONT, fs, "bold"), tags=(tag, symtag))
                if tw >= cw(7) * len(pct_txt) + 4:
                    c.create_text(cx, y0 + 2 * r + 3 + lh(fs) * 1.5, text=pct_txt, fill="#FFFFFF", font=(FONT, 7), tags=(tag, symtag))
            else:
                self._hm_logo(c, base, cx, cy, min(r, m * 0.3), tag, symtag, sc)
        elif tw >= 20 and th >= 20:               # small tile: logo only
            self._hm_logo(c, base, cx, cy, max(4, min(8, m * 0.3)), tag, symtag, sc)

    def _draw_heatmap(self, rows):
        if not hasattr(self, "heatmap_canvas"):
            return
        c = self.heatmap_canvas
        c.delete("all")
        self._heatmap_tile_boxes = []
        self._heatmap_hover = None
        W, H = max(200, c.winfo_width()), max(160, c.winfo_height())
        if not rows:
            c.create_text(W // 2, H // 2, text="Choose STOCK MARKETS or INDICES from the HEATMAP ribbon button",
                          fill=AMBER, font=(FONT, 12, "bold"))
            return
        try:
            sc = float(self.tk.call("tk", "scaling"))
        except Exception:
            sc = 1.333
        legend_h = 30
        area_h = H - legend_h
        groups = {}
        for it in rows:
            groups.setdefault(it.get("sector") or "Miscellaneous", []).append(it)
        tot = {k: sum(i.get("weight", 1.0) for i in v) for k, v in groups.items()}
        grand = sum(tot.values()) or 1.0
        floor = 0.016 * grand                      # every industry keeps a readable block
        order = sorted(groups, key=lambda k: -tot[k])
        sec_rects = _squarify([max(tot[k], floor) for k in order], 0, 0, W, area_h)
        serial = 0
        for sector, (sx, sy, sw, sh) in zip(order, sec_rects):
            if sw < 4 or sh < 4:
                continue
            x1, y1, x2, y2 = sx + 1.5, sy + 1.5, sx + sw - 1.5, sy + sh - 1.5
            header = 16 if (x2 - x1 >= 60 and y2 - y1 >= 36) else 0
            if header:
                maxc = max(4, int((x2 - x1 - 8) / (0.56 * 8 * sc)))
                label = sector + " >"
                if len(label) > maxc:
                    label = sector[:max(1, maxc - 3)].rstrip() + ".. >"
                c.create_text(x1 + 3, y1 + 1, text=label, anchor="nw", fill="#d1d4dc", font=(FONT, 8))
            its = sorted(groups[sector], key=lambda i: -i.get("weight", 1.0))
            trects = _squarify([max(i.get("weight", 1.0), 1e-9) for i in its], x1, y1 + header, x2 - x1, (y2 - y1) - header)
            for item, (tx, ty, tw, th) in zip(its, trects):
                serial += 1
                self._hm_tile(c, item, tx, ty, tx + tw, ty + th, serial, sc)
        # colour legend (-3% ... +3%) and summary, like TradingView's bottom bar
        ly = H - legend_h + 6
        for i, s in enumerate((-3, -2, -1, 0, 1, 2, 3)):
            x0 = 8 + i * 58
            c.create_rectangle(x0, ly, x0 + 56, ly + 5, fill=_hm_color(s), outline="")
            c.create_text(x0 + 28, ly + 9, text=f"{s}%", anchor="n", fill="#9aa0a6", font=(FONT, 8))
        c.create_text(W - 8, ly, anchor="ne", fill="#9aa0a6", font=(FONT, 8),
                      text=f"{len(groups)} industries  |  {len(rows)} stocks  |  tile size = market cap")

    def _heatmap_item_at(self, x, y):
        for x1, y1, x2, y2, item, rect in getattr(self, "_heatmap_tile_boxes", []):
            if x1 <= x <= x2 and y1 <= y <= y2:
                return item, rect
        return None, None

    def _heatmap_motion(self, event):
        item, rect = self._heatmap_item_at(event.x, event.y)
        c = self.heatmap_canvas
        if rect != getattr(self, "_heatmap_hover", None):
            for *_, old_rect in []:  # intentionally no-op; redraw handles base borders
                pass
            old = getattr(self, "_heatmap_hover", None)
            if old:
                try: c.itemconfigure(old, outline="#111111", width=1)
                except Exception: pass
            self._heatmap_hover = rect
            if rect:
                c.itemconfigure(rect, outline="#ffffff", width=2)
        if item:
            self._show_heatmap_hover(item, event.x_root + 16, event.y_root + 16)
        else:
            self._hide_heatmap_hover()

    def _heatmap_leave(self, event=None):
        old = getattr(self, "_heatmap_hover", None)
        if old:
            try: self.heatmap_canvas.itemconfigure(old, outline="#111111", width=1)
            except Exception: pass
        self._heatmap_hover = None
        self._hide_heatmap_hover()

    def _show_heatmap_hover(self, item, x, y):
        if getattr(self, "_heatmap_hover_item", None) == item.get("symbol") and getattr(self, "_heatmap_hover", None):
            try:
                self._heatmap_tip.geometry(f"+{x}+{y}")
                return
            except Exception: pass
        self._hide_heatmap_hover()
        self._heatmap_hover_item = item.get("symbol")
        tip = tk.Toplevel(self)
        self._heatmap_tip = tip
        tip.wm_overrideredirect(True)
        tip.configure(bg="#101820")
        tip.attributes("-topmost", True)
        box = tk.Frame(tip, bg="#101820", highlightbackground="#d5dce2", highlightthickness=1, padx=12, pady=10)
        box.pack()
        mark = tk.Label(box, text=re.sub(r"[^A-Za-z0-9]", "", item.get("symbol", "?").split(".")[0])[:2],
                        bg="#243746", fg="white", font=(FONT, 13, "bold"), width=4, height=2)
        mark.grid(row=0, column=0, rowspan=2, padx=(0, 10), sticky="n")
        tk.Label(box, text=item.get("symbol", ""), bg="#101820", fg="#f3f5f7",
                 font=(FONT, 12, "bold"), anchor="w").grid(row=0, column=1, sticky="w")
        tk.Label(box, text=item.get("company", item.get("symbol", "")), bg="#101820", fg="#b9c5cf",
                 font=(FONT, 9), anchor="w", wraplength=220).grid(row=1, column=1, sticky="w")
        market_cap = item.get("market_cap")
        cap_text = fmt_big(market_cap) if market_cap else "Unavailable"
        lines = [("Price", fmt_price(item.get("last", 0), item.get("symbol", ""))),
                 ("Market cap", cap_text), ("1-day change", f"{item.get('change', 0):+.2f}%")]
        for n, (label, value) in enumerate(lines, start=2):
            tk.Label(box, text=label, bg="#101820", fg="#8fa3b3", font=(FONT, 9), anchor="w").grid(row=n, column=0, sticky="w", pady=(5,0))
            tk.Label(box, text=value, bg="#101820", fg=(GREEN if label == "1-day change" and item.get("change",0)>=0 else RED if label == "1-day change" else "#f3f5f7"),
                     font=(FONT, 9, "bold"), anchor="e").grid(row=n, column=1, sticky="e", pady=(5,0))
        tip.geometry(f"+{x}+{y}")

    def _hide_heatmap_hover(self):
        tip = getattr(self, "_heatmap_tip", None)
        if tip:
            try: tip.destroy()
            except Exception: pass
        self._heatmap_tip = None
        self._heatmap_hover_item = None

    def _heatmap_double_click(self, event):
        current = self.heatmap_canvas.find_closest(event.x, event.y)
        if not current: return
        tags = self.heatmap_canvas.gettags(current[0])
        sym = next((t[4:] for t in tags if t.startswith("sym:")), None)
        if sym:
            self.load_symbol(sym)


    # ==============================================================================
    # CATEGORY 10.7 :: INFLATION MAP TAB
    # ==============================================================================
    # ---- Interactive country inflation map ---------------------------------------------
    def _build_inflation_map_tab(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=8, pady=6)
        self._label(top, "WORLD INFLATION MAP", fg=ORANGE, font=(FONT, 12, "bold")).pack(side="left")
        self._button(top, "REFRESH DATA", self.refresh_inflation_map, bg=ORANGE, fg="#000000").pack(side="right")
        self._label(f, "Scroll to zoom · Hover a country for inflation, GDP, population, land area and CPI data. Data years vary by source.", fg=DIM).pack(fill="x", padx=8)
        self.inflation_status = self._label(f, "Click REFRESH DATA to retrieve World Bank indicators and the latest available CPI dataset.", fg=AMBER)
        self.inflation_status.pack(fill="x", padx=8, pady=4)
        self.inflation_host = tk.Frame(f, bg=BG)
        self.inflation_host.pack(fill="both", expand=True, padx=5, pady=5)
        self._inflation_html = None  # retained for compatibility; native canvas map is used
        self._inflation_loading = False
        self._inflation_features = []
        self._inflation_rows = {}
        self._inflation_zoom = 1.0
        self._inflation_offset = [0.0, 0.0]
        self.inflation_host.bind("<Map>", lambda e: None)

    def refresh_inflation_map(self):
        if self._inflation_loading:
            return
        self._inflation_loading = True
        self.inflation_status.config(text="Downloading country indicators…")
        def job():
            # World Bank API: inflation (annual CPI), GDP, GDP per capita, population and land area.
            indicators = {
                "inflation": "FP.CPI.TOTL.ZG", "gdp": "NY.GDP.MKTP.CD",
                "gdp_pc": "NY.GDP.PCAP.CD", "population": "SP.POP.TOTL", "area": "AG.LND.TOTL.K2"
            }
            merged = {}
            for key, indicator in indicators.items():
                url = f"https://api.worldbank.org/v2/country/all/indicator/{indicator}"
                params = {"format":"json", "per_page":12000, "mrv":5}
                resp = requests.get(url, params=params, timeout=35)
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, list) or len(payload) < 2 or not payload[1]:
                    continue
                # Use the latest non-null value per ISO3 code.
                for row in payload[1]:
                    code = row.get("countryiso3code")
                    val = row.get("value")
                    if not code or not val:
                        continue
                    entry = merged.setdefault(code, {"iso3":code, "country":row.get("country",{}).get("value", code), "years":{}})
                    year = int(row.get("date") or 0)
                    if key not in entry or year > entry.get(key + "_year", 0):
                        entry[key] = float(val)
                        entry[key + "_year"] = year
            # Transparency International CPI data via Our World in Data Grapher.
            cpi_url = "https://ourworldindata.org/grapher/corruption-perception-index.csv"
            try:
                import io
                cpi = pd.read_csv(io.BytesIO(requests.get(cpi_url, timeout=35).content))
                cols = list(cpi.columns)
                entity_col = "Entity" if "Entity" in cols else cols[0]
                code_col = "Code" if "Code" in cols else None
                year_col = "Year" if "Year" in cols else None
                val_col = next((c for c in cols if "corruption perceptions index" in c.lower()), cols[-1])
                cpi = cpi.dropna(subset=[val_col])
                if year_col:
                    cpi = cpi.sort_values(year_col).groupby(code_col or entity_col, as_index=False).tail(1)
                for _, row in cpi.iterrows():
                    code = str(row.get(code_col, "")) if code_col else ""
                    if code and code != "nan" and code in merged:
                        merged[code]["cpi"] = float(row[val_col])
                        merged[code]["cpi_year"] = int(row[year_col]) if year_col else None
                ranked = sorted(((v.get("cpi"), k) for k, v in merged.items() if v.get("cpi") is not None), reverse=True)
                for rank, (_, code) in enumerate(ranked, start=1):
                    merged[code]["cpi_rank"] = rank
            except Exception:
                pass
            rows = [v for v in merged.values() if v.get("inflation") is not None and len(v.get("iso3", "")) == 3]
            # Country geometry is drawn directly on a Tk canvas, so the map remains inside Kronos
            # and does not require a browser or JavaScript engine.
            geo_url = "https://raw.githubusercontent.com/datasets/geo-countries/master/data/countries.geojson"
            geo_resp = requests.get(geo_url, timeout=45)
            geo_resp.raise_for_status()
            return {"rows": rows, "geojson": geo_resp.json()}
        def ok(result):
            self._inflation_loading = False
            rows = result.get("rows", []) if isinstance(result, dict) else []
            geojson = result.get("geojson", {}) if isinstance(result, dict) else {}
            if not rows or not geojson.get("features"):
                self.inflation_status.config(text="No country data or map boundaries returned. Check internet access and retry.")
                return
            try:
                self._inflation_rows = {str(r.get("iso3", "")).upper(): r for r in rows}
                self._inflation_features = geojson.get("features", [])
                self._inflation_zoom = 1.0
                self._inflation_offset = [0.0, 0.0]
                for child in self.inflation_host.winfo_children(): child.destroy()
                self.inflation_canvas = tk.Canvas(self.inflation_host, bg="#090b0e", highlightthickness=0)
                self.inflation_canvas.pack(fill="both", expand=True)
                self.inflation_canvas.bind("<Configure>", lambda e: self._draw_inflation_canvas())
                self.inflation_canvas.bind("<MouseWheel>", self._inflation_zoom_event)
                self.inflation_canvas.bind("<Button-4>", self._inflation_zoom_event)
                self.inflation_canvas.bind("<Button-5>", self._inflation_zoom_event)
                self.inflation_canvas.bind("<Motion>", self._inflation_hover_event)
                self._inflation_tooltip = None
                self._draw_inflation_canvas()
                self.inflation_status.config(text="Interactive world inflation map loaded. Scroll to zoom; hover over a country for details.")
            except Exception as e:
                self.inflation_status.config(text=f"Could not render inflation map: {e}")
        def err(e, tb):
            self._inflation_loading = False
            self.inflation_status.config(text=f"Could not retrieve country data: {e}")
        self.run_bg(job, ok, err)

    def _inflation_colour(self, value):
        try: v = float(value)
        except Exception: return "#343a40"
        if v < 0: return "#164e63"
        if v < 2: return "#0f766e"
        if v < 5: return "#65a30d"
        if v < 10: return "#eab308"
        if v < 20: return "#f97316"
        if v < 50: return "#dc2626"
        return "#7f1d1d"

    def _country_iso3(self, feature):
        props = feature.get("properties", {}) or {}
        for key in ("ISO_A3", "ISO3166-1-Alpha-3", "iso_a3", "ADM0_A3", "ISO3", "A3"):
            val = props.get(key)
            if val and val != "-99": return str(val).upper()
        return ""

    def _draw_inflation_canvas(self):
        canvas = getattr(self, "inflation_canvas", None)
        if not canvas or not canvas.winfo_exists(): return
        w, h = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        canvas.delete("map")
        pad = 12
        base_scale = min((w - 2*pad) / 360.0, (h - 2*pad) / 180.0) * getattr(self, "_inflation_zoom", 1.0)
        ox = w / 2 + self._inflation_offset[0]
        oy = h / 2 + self._inflation_offset[1]
        self._inflation_poly_map = {}
        def project(pt):
            lon, lat = pt[0], max(-85, min(85, pt[1]))
            return ox + lon * base_scale, oy - lat * base_scale
        for feature in self._inflation_features:
            geom = feature.get("geometry") or {}
            typ, coords = geom.get("type"), geom.get("coordinates", [])
            polygons = [coords] if typ == "Polygon" else coords if typ == "MultiPolygon" else []
            code = self._country_iso3(feature)
            row = self._inflation_rows.get(code, {})
            colour = self._inflation_colour(row.get("inflation"))
            for poly in polygons:
                if not poly: continue
                ring = poly[0]
                pts = [coord for pt in ring for coord in project(pt)]
                if len(pts) < 6: continue
                item = canvas.create_polygon(*pts, fill=colour, outline="#111820", width=0.6, tags=("map", "country", "country_" + code))
                self._inflation_poly_map.setdefault(item, (code, row, feature))
        canvas.tag_raise("country")

    def _inflation_zoom_event(self, event):
        delta = getattr(event, "delta", 0)
        if getattr(event, "num", None) == 4: delta = 120
        elif getattr(event, "num", None) == 5: delta = -120
        factor = 1.15 if delta > 0 else 1/1.15
        self._inflation_zoom = max(0.7, min(8.0, self._inflation_zoom * factor))
        self._draw_inflation_canvas()

    def _inflation_hover_event(self, event):
        canvas = self.inflation_canvas
        items = canvas.find_overlapping(event.x, event.y, event.x, event.y)
        country = next((i for i in reversed(items) if i in getattr(self, "_inflation_poly_map", {})), None)
        if country is None:
            if getattr(self, "_inflation_hover_item", None):
                try: canvas.itemconfigure(self._inflation_hover_item, width=0.6, outline="#111820")
                except Exception: pass
            self._inflation_hover_item = None
            if getattr(self, "_inflation_tooltip", None):
                try: self._inflation_tooltip.destroy()
                except Exception: pass
                self._inflation_tooltip = None
            return
        if country == getattr(self, "_inflation_hover_item", None): return
        if getattr(self, "_inflation_hover_item", None):
            try: canvas.itemconfigure(self._inflation_hover_item, width=0.6, outline="#111820")
            except Exception: pass
        self._inflation_hover_item = country
        canvas.itemconfigure(country, width=2.2, outline="#ffffff")
        code, row, feature = self._inflation_poly_map[country]
        props = feature.get("properties", {}) or {}
        name = row.get("country") or props.get("ADMIN") or props.get("name") or code or "Unknown"
        def fmt(k, suffix=""):
            try: return f"{float(row[k]):,.2f}{suffix}"
            except Exception: return "Unavailable"
        text = (f"{name}\nINFLATION: {fmt('inflation', '%')} ({row.get('inflation_year','year n/a')})\n"
                f"GDP: {fmt('gdp')} USD\nGDP per capita: {fmt('gdp_pc')} USD\n"
                f"Population: {fmt('population')}\nLand area: {fmt('area')} km²\n"
                f"Corruption index: {fmt('cpi')} / 100\nCPI rank: {row.get('cpi_rank', 'Unavailable')}")
        if getattr(self, "_inflation_tooltip", None):
            try: self._inflation_tooltip.destroy()
            except Exception: pass
        tip = tk.Toplevel(self)
        tip.overrideredirect(True)
        tip.configure(bg="#15191f")
        tk.Label(tip, text=text, justify="left", bg="#15191f", fg="#f3f4f6", padx=10, pady=8,
                 font=(FONT, 9), relief="solid", bd=1).pack()
        x = min(self.winfo_rootx() + event.x_root - self.winfo_rootx() + 18, self.winfo_rootx()+self.winfo_width()-260)
        y = min(event.y_root + 18, self.winfo_rooty()+self.winfo_height()-190)
        tip.geometry(f"+{max(0,x)}+{max(0,y)}")
        self._inflation_tooltip = tip


    # ==============================================================================
    # CATEGORY 10.8 :: VOLATILITY TAB & PREVIEW
    # ==============================================================================
    # ---- Volatility view ----------------------------------------------------------------
    def _build_volatility_tab(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=8, pady=6)
        self._button(top, "← BACK TO PRICE CHART", lambda: self.show_tab("GP"), bg=ORANGE, fg="#000000").pack(side="left")
        self._label(top, "VOLATILITY GRAPH · ANNUALISED ROLLING REALISED VOLATILITY", fg=AMBER, font=(FONT, 10, "bold")).pack(side="left", padx=12)
        self.vol_full_host = tk.Frame(f, bg=BG)
        self.vol_full_host.pack(fill="both", expand=True)
        self.vol_full_fig = Figure(figsize=(10, 5), dpi=100, facecolor=BG)
        self.vol_full_canvas = FigureCanvasTkAgg(self.vol_full_fig, master=self.vol_full_host)
        self.vol_full_canvas.get_tk_widget().pack(fill="both", expand=True)
        self.vol_full_canvas.get_tk_widget().bind("<Double-Button-1>", lambda e: self.show_tab("GP"))

    def _volatility_series(self):
        df = getattr(self, "df", None)
        if df is None or len(df) < 3:
            return None
        # yfinance may return MultiIndex columns; find the Close level without assuming its order.
        close_col = None
        if isinstance(df.columns, pd.MultiIndex):
            for col in df.columns:
                if any(str(part).strip().lower() == "close" for part in (col if isinstance(col, tuple) else (col,))):
                    close_col = col
                    break
        else:
            close_col = next((c for c in df.columns if str(c).strip().lower() in ("close", "adj close")), None)
        if close_col is None:
            return None
        close = df.loc[:, close_col]
        if isinstance(close, pd.DataFrame): close = close.iloc[:, 0]
        close = pd.to_numeric(close, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
        close = close[close > 0]
        if len(close) < 3: return None
        returns = np.log(close / close.shift(1)).replace([np.inf, -np.inf], np.nan).dropna()
        if len(returns) < 2: return None
        window = min(20, max(2, len(returns) // 5))
        interval = str(getattr(self, "df_interval", "1d"))
        annual_factor = 252
        if interval == "1wk": annual_factor = 52
        elif interval == "1mo": annual_factor = 12
        elif interval.endswith("m"):
            try: annual_factor = 252 * 6.5 * 60 / max(1, int(interval[:-1]))
            except Exception: annual_factor = 252 * 6.5 * 60
        elif interval.endswith("h"):
            try: annual_factor = 252 * 6.5 / max(1, int(interval[:-1]))
            except Exception: annual_factor = 252 * 6.5
        vol = returns.rolling(window, min_periods=2).std() * math.sqrt(annual_factor) * 100
        vol = vol.replace([np.inf, -np.inf], np.nan).dropna()
        return (vol, window) if not vol.empty else None

    def _draw_volatility(self, fig, mini=False):
        fig.clear()
        ax = fig.add_subplot(111)
        ax.set_facecolor(BG)
        for sp in ax.spines.values(): sp.set_color("#333333")
        ax.tick_params(colors=DIM, labelsize=6 if mini else 9)
        ax.grid(True, color="#242424", linewidth=0.6)
        series = self._volatility_series()
        if series is None:
            ax.text(.5,.5,"Load a stock with sufficient price history", color=AMBER, ha="center", va="center", transform=ax.transAxes)
        else:
            vol, window = series
            ax.plot(vol.index, vol.values, color=ORANGE, linewidth=1.1 if mini else 1.7)
            if not mini:
                ax.set_title(f"{self.symbol} · {window}-period rolling realised volatility", color=AMBER)
                ax.set_ylabel("Annualised volatility (%)", color=DIM)
                ax.set_xlabel("Date", color=DIM)
            else:
                ax.set_title("VOLATILITY", color=AMBER, fontsize=8)
            ax.yaxis.set_tick_params(labelcolor=DIM)
            ax.xaxis.set_tick_params(labelcolor=DIM)
        fig.tight_layout(pad=1.0 if mini else 2.0)

    def _show_volatility_preview(self):
        # Replace forecast text/table area with a compact plot; double-click opens the full view.
        self.txt_fc.pack_forget()
        self._right_tree_wrap.pack_forget()
        if self._vol_preview is None:
            self._vol_preview = tk.Frame(self._right_parent, bg=BG)
            self._vol_preview.pack(fill="both", expand=True, padx=6, pady=6)
            self.vol_mini_fig = Figure(figsize=(3.4, 2.0), dpi=80, facecolor=BG)
            self.vol_mini_canvas = FigureCanvasTkAgg(self.vol_mini_fig, master=self._vol_preview)
            self.vol_mini_canvas.get_tk_widget().pack(fill="both", expand=True)
            self.vol_mini_canvas.get_tk_widget().bind("<Double-Button-1>", lambda e: self._open_full_volatility())
            self._button(self._vol_preview, "DOUBLE-CLICK GRAPH TO EXPAND", self._open_full_volatility).pack(fill="x")
        self._draw_volatility(self.vol_mini_fig, mini=True)
        self.vol_mini_canvas.draw_idle()

    def _open_full_volatility(self):
        self._draw_volatility(self.vol_full_fig, mini=False)
        self.vol_full_canvas.draw_idle()
        self.show_tab("VOL")

    def _restore_right_standard_widgets(self):
        if self._vol_preview is not None:
            self._vol_preview.pack_forget()
        self.txt_fc.pack(fill="x", padx=6)
        self._right_tree_wrap.pack(fill="both", expand=True, padx=6, pady=6)


    # ==============================================================================
    # CATEGORY 10.9 :: DESCRIPTION & HELP TABS
    # ==============================================================================
    def _build_des_tab(self, f):
        self.txt_des = tk.Text(f, bg=PANEL, fg=WHITE, font=(FONT, 10), relief="flat", wrap="word", bd=0, padx=10, pady=8)
        self.txt_des.pack(fill="both", expand=True, padx=4, pady=4)
        self.txt_des.tag_configure("k", foreground=AMBER, font=(FONT, 10, "bold"))
        self.txt_des.tag_configure("h", foreground=ORANGE, font=(FONT, 13, "bold"))
        self.txt_des.insert("1.0", "Load a security to see its description.")
        self.txt_des.configure(state="disabled")

    def _build_help_tab(self, f):
        t = tk.Text(f, bg=PANEL, fg=WHITE, font=(FONT, 10), relief="flat", wrap="none", bd=0, padx=10, pady=8)
        t.pack(fill="both", expand=True, padx=4, pady=4)
        t.insert("1.0", HELP_TEXT)
        t.configure(state="disabled")


    # ==============================================================================
    # CATEGORY 10.10 :: RIGHT PANEL (forecast engine & views)
    # ==============================================================================
    def _build_right(self, parent):
        # Retain the actual parent so the volatility preview can be mounted in this panel.
        self._right_parent = parent
        self.lbl_sym = tk.Label(parent, text="--", bg=BG, fg=AMBER, font=(FONT, 17, "bold"), anchor="w")
        self.lbl_sym.pack(fill="x", padx=8, pady=(6, 0))
        self.lbl_name = tk.Label(parent, text="No security loaded", bg=BG, fg=WHITE, font=(FONT, 9), anchor="w")
        self.lbl_name.pack(fill="x", padx=8)
        self.lbl_px = tk.Label(parent, text="", bg=BG, fg=WHITE, font=(FONT, 22, "bold"), anchor="w")
        self.lbl_px.pack(fill="x", padx=8)
        self.lbl_chg = tk.Label(parent, text="", bg=BG, fg=WHITE, font=(FONT, 11, "bold"), anchor="w")
        self.lbl_chg.pack(fill="x", padx=8)

        box = tk.LabelFrame(parent, text=" KRONOS FORECAST ENGINE ", bg=BG, fg=ORANGE, font=(FONT, 10, "bold"),
                            bd=1, relief="solid", labelanchor="nw")
        box.pack(fill="x", padx=6, pady=8)
        g = tk.Frame(box, bg=BG)
        g.pack(fill="x", padx=6, pady=6)
        rows = [("MODEL", ttk.Combobox(g, values=list(MODELS), width=13, state="readonly", textvariable=self.var_model),
                 "DEVICE", ttk.Combobox(g, values=["auto", "cpu", "cuda:0"], width=7, state="readonly", textvariable=self.var_device)),
                ("LOOKBACK", self._spin(g, self.var_look, 32, 2048, 16, 7),
                 "HORIZON", self._spin(g, self.var_hor, 1, 512, 1, 7)),
                ("TEMP T", self._spin(g, self.var_T, 0.1, 3.0, 0.1, 7, "%.2f"),
                 "TOP-P", self._spin(g, self.var_topp, 0.05, 1.0, 0.05, 7, "%.2f")),
                ("PATHS", self._spin(g, self.var_paths, 1, 50, 1, 7), None, None)]
        for r, (l1, w1, l2, w2) in enumerate(rows):
            self._label(g, l1).grid(row=r, column=0, sticky="w", pady=2)
            w1.grid(row=r, column=1, sticky="w", padx=(4, 10), pady=2)
            if l2:
                self._label(g, l2).grid(row=r, column=2, sticky="w", pady=2)
                w2.grid(row=r, column=3, sticky="w", padx=4, pady=2)
        self._check(g, "BACKTEST (hold-out)", self.var_bt).grid(row=3, column=2, columnspan=2, sticky="w")
        b = tk.Frame(box, bg=BG)
        b.pack(fill="x", padx=6, pady=(0, 6))
        self.btn_run = self._button(b, "> RUN FORECAST", self.run_forecast, bg=ORANGE, fg="#000000")
        self.btn_run.pack(side="left", padx=2)
        self._button(b, "CLEAR", self.clear_forecast).pack(side="left", padx=2)
        self._button(b, "EXPORT CSV", self.export_forecast).pack(side="left", padx=2)

        vbar = tk.Frame(parent, bg=BG)
        vbar.pack(fill="x", padx=6, pady=(0, 3))
        for key, label in (("LIVE", "LIVE DATA"), ("FORECAST", "FORECAST"), ("COMPARE", "IMPORT COMPARE"), ("VOLATILITY", "VOLATILITY")):
            vb = tk.Button(vbar, text=label, command=lambda k=key: self.set_view(k), bg="#262626", fg=AMBER,
                           activebackground=ORANGE, activeforeground="#000000", relief="flat", bd=0, padx=8, pady=2,
                           font=(FONT, 9, "bold"), cursor="hand2")
            vb.pack(side="left", padx=1)
            self._view_btns[key] = vb
        self._view_btns["LIVE"].configure(bg=ORANGE, fg="#000000")
        self.txt_fc = tk.Text(parent, bg=PANEL, fg=WHITE, font=(FONT, 10), relief="flat", wrap="none", height=17,
                              bd=0, padx=8, pady=6)
        self.txt_fc.pack(fill="x", padx=6)
        for tag, color, bold in (("k", DIM, False), ("v", WHITE, False), ("up", GREEN, True), ("dn", RED, True),
                                 ("h", ORANGE, True), ("a", AMBER, True), ("c", CYAN, False)):
            self.txt_fc.tag_configure(tag, foreground=color, font=(FONT, 10, "bold" if bold else "normal"))
        self._write(self.txt_fc, [("Load a security, then press RUN FORECAST (F3).\n", "k"),
                                  ("Experimental model output - not financial advice.", "k")])
        wrap, self.tree_fc = self._tree(parent, [("t", "TIME"), ("o", "OPEN"), ("h", "HIGH"), ("l", "LOW"), ("c", "CLOSE")],
                                        [100, 68, 68, 68, 68], ["w", "e", "e", "e", "e"], height=8)
        wrap.pack(fill="both", expand=True, padx=6, pady=6)
        self._right_tree_wrap = wrap
        self.txt_fc.configure(width=46)   # compact right panel (keeps all 44-char report lines visible)
        self._vol_preview = None


    # ==============================================================================
    # CATEGORY 10.11 :: STATUS BAR & KEY BINDINGS
    # ==============================================================================
    def _build_status(self):
        bar = tk.Frame(self, bg="#111111")
        bar.pack(fill="x", side="bottom")
        self.lbl_status = tk.Label(bar, text="READY", bg="#111111", fg=AMBER, font=(FONT, 10), anchor="w")
        self.lbl_status.pack(side="left", fill="x", expand=True, padx=8, pady=2)
        self.lbl_model = tk.Label(bar, text="", bg="#111111", fg=DIM, font=(FONT, 9))
        self.lbl_model.pack(side="right", padx=8)
        self._update_model_label()

    def _bind_keys(self):
        self.bind("<F1>", lambda e: self.show_tab("HELP"))
        self.bind("<F2>", lambda e: self.show_tab("GP"))
        self.bind("<F3>", lambda e: self.open_world())
        self.bind("<F4>", lambda e: self.refresh_all())
        self.bind("<F5>", lambda e: self.show_tab("SECF"))
        self.bind("<Escape>", lambda e: self.cmd.focus_set())


    # ==============================================================================
    # CATEGORY 10.12 :: APP PLUMBING (queues, threads, status, tabs, saving)
    # ==============================================================================
    # ------------------------------------------------------------------ plumbing
    def _pump(self):
        try:
            while True:
                fn = self.ui_q.get_nowait()
                try:
                    fn()
                except Exception:
                    traceback.print_exc()
        except queue.Empty:
            pass
        self.after(50, self._pump)

    def _tick(self):
        now = dt.datetime.now()
        utc = dt.datetime.now(dt.timezone.utc)
        self.lbl_clock.config(text=f"{now:%a %d %b %Y  %H:%M:%S} LOCAL\n{utc:%H:%M:%S} UTC")
        t = time.time()
        if t - self._last_wl > 60:
            self.refresh_watchlist()
        if self.world_loaded and t - self._last_world > 180:
            self.refresh_world()
        self.after(1000, self._tick)

    def run_bg(self, fn, ok=None, err=None):
        def target():
            try:
                res = fn()
            except Exception as e:
                tb = traceback.format_exc()
                self.ui_q.put(lambda e=e, tb=tb: (err or self._default_err)(e, tb))
                return
            if ok:
                self.ui_q.put(lambda: ok(res))
        threading.Thread(target=target, daemon=True).start()

    def _default_err(self, e, tb=None):
        print(tb or e)
        self.set_status(str(e), "err")

    def post_status(self, text, kind="info"):
        self.ui_q.put(lambda: self.set_status(text, kind))

    def set_status(self, text, kind="info"):
        color = {"info": AMBER, "ok": GREEN, "err": RED}.get(kind, AMBER)
        self.lbl_status.config(text=str(text).replace("\n", " ")[:240], fg=color)

    def _update_model_label(self):
        k = self.kronos_dir if self.kronos_dir else "NOT SET (type KDIR)"
        self.lbl_model.config(text=f"Kronos folder: {k}")

    def _select_tab(self, key):
        """Select a notebook page; works for pages hidden from the tab strip."""
        frame = self.tabs[key]
        self.nb.select(frame)
        if self.nb.select() != str(frame):      # safety net: some Tk builds refuse hidden tabs
            self.nb.add(frame)
            self.nb.select(frame)

    def show_tab(self, key):
        self._select_tab(key)
        self.cmd.focus_set()
        if key == "ECON" and not self._inflation_loading and not self._inflation_features:
            self.after(150, self.refresh_inflation_map)
        elif key == "VOL":
            try:
                self._draw_volatility(self.vol_full_fig, mini=False)
                self.vol_full_canvas.draw_idle()
            except Exception:
                pass

    def _schedule_save_pane_sizes(self, event=None):
        if self._pane_save_after:
            try: self.after_cancel(self._pane_save_after)
            except Exception: pass
        self._pane_save_after = self.after(500, self._save_pane_sizes)

    def _save_pane_sizes(self):
        self._pane_save_after = None
        try:
            if not self._paned or len(self._paned.panes()) < 3:
                return
            panes = self._paned.panes()
            x1 = self._paned.sash_coord(0)[0]
            x2 = self._paned.sash_coord(1)[0]
            self.cfg["pane_left_width"] = max(190, int(x1))
            save_config(self.cfg)
        except Exception:
            pass

    def _restore_pane_sizes(self):
        try:
            if not self._paned or len(self._paned.panes()) < 3:
                return
            width = self._paned.winfo_width()
            if width < 500:
                self.after(500, self._restore_pane_sizes)
                return
            left = int(self.cfg.get("pane_left_width", 290))
            right = RIGHT_PANE_WIDTH
            left = max(190, min(left, width - 700))
            right = max(150, min(right, width - left - 420))
            self._paned.sash_place(0, left, 0)
            self._paned.sash_place(1, width - right - int(self._paned.cget("sashwidth")), 0)
        except Exception:
            pass

    def save(self):
        self.cfg.update({"watch": self.watch, "interval": self.var_int.get(), "period": self.var_per.get(),
                         "model": self.var_model.get(), "last_symbol": self.symbol or self.cfg.get("last_symbol"),
                         "kronos_dir": self.kronos_dir})
        self._save_pane_sizes()
        save_config(self.cfg)

    def on_close(self):
        self.save()
        self.destroy()

    def _startup(self):
        if not self.kronos_dir:
            self.set_status("Kronos folder not found - forecasting needs it. Type KDIR to select it.", "err")
            if messagebox.askyesno(APP_NAME, "Could not find the Kronos folder automatically.\n\n"
                                   "Select the folder that contains the 'model' directory and requirements.txt now?"):
                self.pick_kronos_dir()
        self.refresh_watchlist()
        self.load_symbol(self.cfg.get("last_symbol") or "^GSPC")
        self.cmd.focus_set()

    def pick_kronos_dir(self):
        d = filedialog.askdirectory(title="Select your Kronos folder (contains 'model' and requirements.txt)")
        if not d:
            return
        if not is_kronos_dir(d):
            messagebox.showerror(APP_NAME, "That folder does not contain a 'model' directory from Kronos.")
            return
        self.kronos_dir = os.path.abspath(d)
        self._kronos = None
        self.predictors.clear()
        self.save()
        self._update_model_label()
        self.set_status("Kronos folder set.", "ok")


    # ==============================================================================
    # CATEGORY 10.13 :: COMMAND LINE
    # ==============================================================================
    # ------------------------------------------------------------------ command line
    def _hist_nav(self, d):
        if not self.cmd_hist:
            return "break"
        self.hist_pos = max(0, min(len(self.cmd_hist), self.hist_pos + d))
        self.cmd.delete(0, "end")
        if self.hist_pos < len(self.cmd_hist):
            self.cmd.insert(0, self.cmd_hist[self.hist_pos])
        return "break"

    def _on_cmd_enter(self, _e):
        text = self.cmd.get().strip()
        self.cmd.delete(0, "end")
        if not text:
            return
        self.cmd_hist.append(text)
        self.hist_pos = len(self.cmd_hist)
        try:
            self.run_command(text)
        except Exception as e:
            traceback.print_exc()
            self.set_status(f"Command failed: {e}", "err")

    def run_command(self, text):
        tok = text.split()
        head = tok[0].upper()
        arg = " ".join(tok[1:])
        if head in ("HELP", "?"):
            self.show_tab("HELP")
        elif head in ("WEI", "WORLD", "MKT"):
            self.open_world()
        elif head in ("SECF", "SEARCH"):
            self.show_tab("SECF")
            if arg:
                self.search(arg)
        elif head in ("FCST", "FORECAST", "RUN"):
            if len(tok) > 1 and tok[1].isdigit():
                self.var_hor.set(int(tok[1]))
            self.run_forecast()
        elif head in ("GP", "CHART"):
            self.show_tab("GP")
        elif head == "DES":
            self.show_tab("DES")
        elif head == "NEWS":
            self.show_tab("NEWS")
        elif head in ("HEATMAP", "HM"):
            self.open_heatmap_menu()
        elif head == "ADD":
            self.add_watch(tok[1].upper() if len(tok) > 1 else None)
        elif head in ("DEL", "REMOVE"):
            self.del_watch(tok[1].upper() if len(tok) > 1 else None)
        elif head == "INT":
            v = arg.lower()
            if v in INTERVAL_PERIODS:
                self.var_int.set(v)
                self._on_interval(None)
            else:
                self.set_status("Valid intervals: " + " ".join(INTERVAL_PERIODS), "err")
        elif head == "PER":
            v = arg.lower()
            if v in INTERVAL_PERIODS[self.var_int.get()]:
                self.var_per.set(v)
                self.reload()
            else:
                self.set_status("Valid periods for this interval: " + " ".join(INTERVAL_PERIODS[self.var_int.get()]), "err")
        elif head == "MODEL":
            name = next((m for m in MODELS if arg.lower() and arg.lower() in m.lower()), None)
            if name:
                self.var_model.set(name)
                self._update_model_label()
                self.set_status(f"Model set to {name}.", "ok")
            else:
                self.set_status("Models: " + ", ".join(MODELS), "err")
        elif head == "REFRESH":
            self.refresh_all()
        elif head in ("EXIT", "QUIT"):
            self.on_close()
        elif head == "KDIR":
            self.pick_kronos_dir()
        elif head in ("IMPORT", "IMP"):
            self.import_prediction()
        elif head in ("CLRIMP", "UNIMPORT"):
            self.clear_import()
        else:
            self._cmd_symbol(tok)

    def _cmd_symbol(self, tok):
        sym = tok[0].upper()
        suffix = None
        then = None
        for t in (x.upper() for x in tok[1:]):
            if t in SEC_WORDS:
                continue
            if t in ("FCST", "FORECAST"):
                then = "FCST"
            elif t in ("GP", "CHART"):
                then = "GP"
            elif t == "DES":
                then = "DES"
            elif t == "NEWS":
                then = "NEWS"
            elif t in BBG_CODES:
                suffix = BBG_CODES[t]
        if suffix and "." not in sym and not sym.startswith("^") and not sym.endswith("=X"):
            sym += suffix
        self.load_symbol(sym, then)


    # ==============================================================================
    # CATEGORY 10.14 :: DATA LOADING
    # ==============================================================================
    # ------------------------------------------------------------------ loading data
    def _on_interval(self, _e):
        iv = self.var_int.get()
        periods = INTERVAL_PERIODS[iv]
        self.cb_per.configure(values=periods)
        if self.var_per.get() not in periods:
            self.var_per.set(DEFAULT_PERIOD[iv])
        self.reload()

    def reload(self):
        if self.symbol:
            self.load_symbol(self.symbol)

    def load_symbol(self, sym, then=None):
        sym = (sym or "").strip().upper()
        if not sym or any(ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789^.-=&_" for ch in sym):
            self.set_status(f"'{sym}' is not a valid ticker. Use SECF <name> to search.", "err")
            return
        self._load_id += 1
        lid = self._load_id
        interval, period = self.var_int.get(), self.var_per.get()
        self.set_status(f"Loading {sym}  [{interval} / {period}] ...")

        def job():
            df = fetch_history(sym, period, interval)
            return df, fetch_quote(sym)

        def ok(res):
            if lid != self._load_id:
                return
            df, q = res
            new_symbol = sym != self.symbol
            self.symbol, self.df, self.quote, self.df_interval = sym, df, q, interval
            self._loaded_period = period
            self._tfmt = {"1mo": "%b %Y", "1wk": "%d %b %y", "1d": "%d %b %y"}.get(interval, "%d %b %H:%M")
            self.fc = None
            self._clear_forecast_panel()
            self._after_load_hook(new_symbol)
            if new_symbol:
                self.meta, self.info = {}, {}
                self.news_links = {}
                self.tree_news.delete(*self.tree_news.get_children())
                self._render_des()
            self.draw_chart()
            self.update_header()
            self.set_status(f"{sym} loaded - {len(df):,} bars ({interval}), "
                            f"{df.index[0]:%Y-%m-%d} to {df.index[-1]:%Y-%m-%d %H:%M}", "ok")
            self.show_tab("GP") if then in (None, "GP", "FCST") else None
            self.cfg["last_symbol"] = sym
            if new_symbol:
                self._start_meta(sym, lid)
            if then == "FCST":
                self.after(100, self.run_forecast)
            elif then in ("DES", "NEWS"):
                self.show_tab(then)

        def err(e, tb):
            if lid != self._load_id:
                return
            print(tb)
            self.set_status(str(e), "err")

        self.run_bg(job, ok, err)

    def _start_meta(self, sym, lid):
        def safe(fn, default):
            try:
                return fn()
            except Exception:
                return default

        def job():
            t = yf.Ticker(sym)
            meta = {}
            fi = safe(lambda: t.fast_info, None)
            if fi is not None:
                meta["currency"] = safe(lambda: fi["currency"], "")
                meta["exchange"] = safe(lambda: fi["exchange"], "")
            info = safe(lambda: t.info, {}) or {}
            news = safe(lambda: t.news, []) or []
            return meta, info, news

        def ok(res):
            if lid != self._load_id:
                return
            self.meta, self.info, news = res
            self.update_header()
            self._render_des()
            self._render_news(news)

        self.run_bg(job, ok, lambda e, tb: None)

    def update_header(self):
        if self.df is None:
            return
        name = self.info.get("longName") or self.info.get("shortName") or ""
        extra = " | ".join(x for x in (self.meta.get("exchange"), self.meta.get("currency")) if x)
        self.lbl_sym.config(text=self.symbol)
        self.lbl_name.config(text=(name + ("   [" + extra + "]" if extra else "")) or " ")
        if self.quote:
            last, chg, pct = self.quote
        else:
            last = float(self.df["Close"].iloc[-1])
            prev = float(self.df["Close"].iloc[-2])
            chg, pct = last - prev, (last / prev - 1) * 100 if prev else 0.0
        color = GREEN if chg > 0 else RED if chg < 0 else WHITE
        self.lbl_px.config(text=fmt_price(last, self.symbol))
        self.lbl_chg.config(text=f"{chg:+,.4f}   {pct:+.2f}%" if abs(chg) < 1 else f"{chg:+,.2f}   {pct:+.2f}%", fg=color)


    # ==============================================================================
    # CATEGORY 10.15 :: SECURITY DESCRIPTION & NEWS PANEL
    # ==============================================================================
    def _render_des(self):
        t = self.txt_des
        t.configure(state="normal")
        t.delete("1.0", "end")
        info = self.info or {}
        if not self.symbol:
            t.insert("1.0", "Load a security to see its description.")
            t.configure(state="disabled")
            return
        t.insert("end", f"{info.get('longName') or info.get('shortName') or self.symbol}   ({self.symbol})\n\n", "h")
        fields = [("Type", "quoteType"), ("Exchange", "fullExchangeName"), ("Currency", "currency"),
                  ("Country", "country"), ("City", "city"), ("Sector", "sector"), ("Industry", "industry"),
                  ("Market cap", "marketCap"), ("Enterprise value", "enterpriseValue"),
                  ("Revenue (TTM)", "totalRevenue"), ("Gross profit", "grossProfits"),
                  ("EBITDA", "ebitda"), ("Operating cash flow", "operatingCashflow"),
                  ("Free cash flow", "freeCashflow"), ("Total cash", "totalCash"),
                  ("Total debt", "totalDebt"), ("Debt / equity", "debtToEquity"),
                  ("Current ratio", "currentRatio"), ("Quick ratio", "quickRatio"),
                  ("Profit margin", "profitMargins"), ("Operating margin", "operatingMargins"),
                  ("Gross margin", "grossMargins"), ("Return on assets", "returnOnAssets"),
                  ("Return on equity", "returnOnEquity"), ("Trailing P/E", "trailingPE"),
                  ("Forward P/E", "forwardPE"), ("Price / sales", "priceToSalesTrailing12Months"),
                  ("Price / book", "priceToBook"), ("PEG ratio", "pegRatio"),
                  ("EV / EBITDA", "enterpriseToEbitda"), ("EPS (TTM)", "trailingEps"),
                  ("Forward EPS", "forwardEps"), ("Dividend rate", "dividendRate"),
                  ("Dividend yield", "dividendYield"), ("Payout ratio", "payoutRatio"),
                  ("Shares outstanding", "sharesOutstanding"), ("Float shares", "floatShares"),
                  ("Short % of float", "shortPercentOfFloat"), ("52-week high", "fiftyTwoWeekHigh"),
                  ("52-week low", "fiftyTwoWeekLow"), ("50-day average", "fiftyDayAverage"),
                  ("200-day average", "twoHundredDayAverage"), ("Average volume", "averageVolume"),
                  ("Employees", "fullTimeEmployees"), ("Target mean price", "targetMeanPrice"),
                  ("Analyst recommendation", "recommendationKey"), ("Website", "website")]
        shown = 0
        for label, key in fields:
            v = info.get(key)
            if v in (None, ""):
                continue
            if key in ("marketCap", "enterpriseValue", "totalRevenue", "grossProfits", "ebitda", "operatingCashflow", "freeCashflow", "totalCash", "totalDebt", "averageVolume", "sharesOutstanding", "floatShares"):
                v = fmt_big(v)
            elif key in ("profitMargins", "operatingMargins", "grossMargins", "returnOnAssets", "returnOnEquity", "dividendYield", "payoutRatio", "shortPercentOfFloat") and isinstance(v, (int, float)):
                v = f"{v*100:.2f}%"
            elif isinstance(v, float):
                v = f"{v:,.2f}"
            elif isinstance(v, int):
                v = f"{v:,}"
            t.insert("end", f"{label:<16}", "k")
            t.insert("end", f"{v}\n")
            shown += 1
        if not shown:
            for label, key in (("Exchange", "exchange"), ("Currency", "currency")):
                if self.meta.get(key):
                    t.insert("end", f"{label:<16}", "k")
                    t.insert("end", f"{self.meta[key]}\n")
                    shown += 1
        if not shown:
            t.insert("end", "No descriptive data available for this security.\n")
        if info.get("longBusinessSummary"):
            t.insert("end", "\nBUSINESS SUMMARY\n", "k")
            t.insert("end", info["longBusinessSummary"] + "\n")
        t.configure(state="disabled")


    def refresh_company_news(self):
        if not self.symbol:
            messagebox.showwarning(APP_NAME, "Load a company/security first.")
            return
        if self.news_loading:
            return
        self.news_loading = True
        symbol = self.symbol
        company = self.info.get("longName") or self.info.get("shortName") or self.meta.get("longName") or symbol
        self.lbl_news_title.config(text=f"NEWS - {symbol} (searching available coverage...)")
        self.set_status(f"Fetching Google News + GDELT coverage for {company}...", "info")
        def job():
            rows, errors = fetch_company_news(company, symbol, days=365)
            # Fetching article metadata is network-bound; report a useful failure only if both sources failed.
            if not rows and errors:
                raise RuntimeError("No news could be retrieved. " + " | ".join(errors))
            return rows, errors
        def ok(result):
            rows, errors = result
            self.news_loading = False
            if symbol != self.symbol:
                return
            self.news_rows = rows
            self.news_links = {}
            self.tree_news.delete(*self.tree_news.get_children())
            self.lbl_news_title.config(text=f"NEWS - {symbol} ({len(rows)} articles found; available source coverage)")
            for i, item in enumerate(rows):
                iid = f"news_{i}"
                self.tree_news.insert("", "end", iid=iid,
                    values=(market_time(item.get("date_dt"), self.symbol, "%Y-%m-%d %H:%M"),
                            item.get("source", "Unknown"), item.get("title", "")), tags=("flat",))
                self.news_links[iid] = item.get("url", "")
            if rows:
                first = self.tree_news.get_children()[0]
                self.tree_news.selection_set(first)
                self.tree_news.focus(first)
                status = f"Loaded {len(rows)} distinct news articles from Google News and GDELT."
                if errors:
                    status += " One source may have failed; see console for details."
                self.set_status(status, "ok")
            else:
                self.tree_news.insert("", "end", iid="news_none", values=("", "", "No headlines found for this security."))
                self.set_status("No news found for this security in the sources' available coverage.", "err")
            for err in errors:
                print("News source warning:", err)
        def err(e, tb):
            self.news_loading = False
            print(tb)
            self.set_status(f"News retrieval failed: {e}", "err")
            messagebox.showerror(APP_NAME, f"Could not retrieve company news:\n\n{e}")
        self.run_bg(job, ok, err)

    def _render_news(self, news):
        # Yahoo's small metadata feed is no longer used as the main news source.
        # Fetch the combined Google News + GDELT results only when the News tab is active,
        # avoiding an expensive crawl every time the user changes ticker.
        try:
            if self.nb.select() == str(self.tabs["NEWS"]):
                self.after(150, self.refresh_company_news)
        except Exception:
            pass

    def _open_news(self, e):
        iid = self.tree_news.identify_row(e.y) if e is not None else (self.tree_news.selection()[0] if self.tree_news.selection() else "")
        if not iid:
            return
        url = self.news_links.get(iid)
        if url:
            webbrowser.open(url)
            self.set_status("Opening article in your default browser.", "info")


    # ==============================================================================
    # CATEGORY 10.16 :: WATCHLIST, WORLD MONITOR & SEARCH
    # ==============================================================================
    # ------------------------------------------------------------------ watchlist / world / search
    def _tree_open(self, tree, e):
        iid = tree.identify_row(e.y) if e is not None else (tree.selection()[0] if tree.selection() else "")
        if not iid or iid.startswith("cat:"):
            return
        sym = tree.set(iid, "sym") if tree is not self.tree_wl else iid
        if sym:
            self.load_symbol(sym)

    def add_watch(self, sym=None):
        sym = (sym or self.symbol or "").upper()
        if not sym:
            return
        if sym in self.watch:
            self.set_status(f"{sym} is already on the watchlist.")
            return
        self.watch.append(sym)
        self.save()
        self._render_watch()
        self.refresh_watchlist()
        self.set_status(f"{sym} added to watchlist.", "ok")

    def del_watch(self, sym=None):
        if sym is None:
            sel = self.tree_wl.selection()
            sym = sel[0] if sel else None
        if sym and sym in self.watch:
            self.watch.remove(sym)
            self.wl_quotes.pop(sym, None)
            self.save()
            self._render_watch()
            self.set_status(f"{sym} removed from watchlist.", "ok")

    def _render_watch(self):
        tree = self.tree_wl
        tree.delete(*tree.get_children())
        for sym in self.watch:
            q = self.wl_quotes.get(sym)
            if q:
                last, chg, pct = q
                tag = "up" if chg > 0 else "dn" if chg < 0 else "flat"
                vals = (sym, fmt_price(last, sym), f"{chg:+.2f}", f"{pct:+.2f}%")
            else:
                tag, vals = "flat", (sym, "--", "", "")
            tree.insert("", "end", iid=sym, values=vals, tags=(tag,))

    def refresh_watchlist(self):
        if self._wl_busy or not self.watch:
            return
        self._wl_busy = True
        self._last_wl = time.time()
        syms = list(self.watch)

        def job():
            with ThreadPoolExecutor(max_workers=6) as ex:
                return dict(zip(syms, ex.map(fetch_quote, syms)))

        def ok(res):
            self._wl_busy = False
            self.wl_quotes.update({k: v for k, v in res.items() if v})
            self._render_watch()
            self.lbl_wl_time.config(text=f" updated {market_time(dt.datetime.now(dt.timezone.utc), self.symbol, '%H:%M:%S')}")

        def err(e, tb):
            self._wl_busy = False
            print(tb)

        self.run_bg(job, ok, err)

    def open_world(self):
        self.show_tab("WEI")
        if not self.world_loaded:
            self.refresh_world()

    def refresh_world(self):
        if self._world_busy:
            return
        self._world_busy = True
        self._last_world = time.time()
        self.lbl_world_time.config(text="refreshing ...")
        syms = [s for _c, items in WORLD for _n, s in items]

        def job():
            with ThreadPoolExecutor(max_workers=6) as ex:
                return dict(zip(syms, ex.map(fetch_quote, syms)))

        def ok(res):
            self._world_busy = False
            self.world_loaded = True
            for sym, q in res.items():
                if not self.tree_world.exists(sym):
                    continue
                if q:
                    last, chg, pct = q
                    tag = "up" if chg > 0 else "dn" if chg < 0 else "flat"
                    name = self.tree_world.set(sym, "name")
                    self.tree_world.item(sym, values=(name, sym, fmt_price(last, sym), f"{chg:+.2f}", f"{pct:+.2f}%"),
                                         tags=(tag,))
                else:
                    name = self.tree_world.set(sym, "name")
                    self.tree_world.item(sym, values=(name, sym, "n/a", "", ""), tags=("flat",))
            self.lbl_world_time.config(text=f"updated {market_time(dt.datetime.now(dt.timezone.utc), self.symbol, '%H:%M:%S')}   (double-click a row to open its chart)")

        def err(e, tb):
            self._world_busy = False
            self.lbl_world_time.config(text="refresh failed")
            print(tb)

        self.run_bg(job, ok, err)

    def refresh_all(self):
        self._last_wl = 0
        self.refresh_watchlist()
        if self.world_loaded:
            self.refresh_world()
        self.reload()

    def search(self, query):
        query = (query or "").strip()
        if not query:
            return
        self.show_tab("SECF")
        self.ent_search.delete(0, "end")
        self.ent_search.insert(0, query)
        self.set_status(f"Searching for '{query}' ...")

        def ok(rows):
            tree = self.tree_sr
            tree.delete(*tree.get_children())
            for i, (sym, name, typ, exch) in enumerate(rows):
                tree.insert("", "end", iid=f"r{i}", values=(sym, name, typ, exch), tags=("flat",))
            self.set_status(f"{len(rows)} result(s) for '{query}' - double-click to open.", "ok" if rows else "err")

        self.run_bg(lambda: search_symbols(query), ok)


    # ==============================================================================
    # CATEGORY 10.17 :: CHART RENDERING & MOUSE INTERACTION
    # ==============================================================================
    # ------------------------------------------------------------------ chart
    def _style_ax(self, ax):
        ax.set_facecolor(BG)
        for s in ax.spines.values():
            s.set_color("#2A2A2A")
        ax.tick_params(colors=DIM, labelsize=8, length=3)
        ax.grid(True, color="#1A1A1A", linewidth=0.7)
        ax.set_axisbelow(True)
        ax.yaxis.tick_right()
        ax.yaxis.set_label_position("right")

    def _fmt_x(self, x, _pos=None):
        i = int(round(x))
        if 0 <= i < len(self.all_times):
            return market_time(self.all_times[i], self.symbol, self._tfmt)
        return ""

    def redraw(self):
        if self.df is not None:
            self.draw_chart(keep_view=True)

    def draw_chart(self, keep_view=False):
        old_xlim = self.axp.get_xlim() if (keep_view and self.axp is not None and self.df is not None) else None
        fig = self.fig
        fig.clear()
        df = self.df
        show_vol = bool(self.var_vol.get())
        if show_vol:
            gs = fig.add_gridspec(2, 1, height_ratios=[4, 1], hspace=0.04, left=0.01, right=0.925, top=0.93, bottom=0.075)
            axp = fig.add_subplot(gs[0])
            axv = fig.add_subplot(gs[1], sharex=axp)
        else:
            fig.subplots_adjust(left=0.01, right=0.925, top=0.93, bottom=0.075)
            axp = fig.add_subplot(111)
            axv = None
        self.axp, self.axv = axp, axv
        for ax in (axp, axv):
            if ax is not None:
                self._style_ax(ax)

        if df is None or df.empty:
            axp.text(0.5, 0.5, "ENTER A SECURITY IN THE COMMAND LINE\n\nAAPL    RELIANCE.NS    ^N225    BTC-USD\nor   SECF toyota",
                     transform=axp.transAxes, ha="center", va="center", color=AMBER, fontsize=12)
            axp.set_xticks([])
            axp.set_yticks([])
            if axv is not None:
                axv.set_xticks([])
                axv.set_yticks([])
            self.canvas.draw_idle()
            return

        # Normalize chart columns defensively; Volume is optional in some market feeds.
        if isinstance(df.columns, pd.MultiIndex):
            flat_cols = []
            for col in df.columns:
                parts = [str(part) for part in col]
                flat_cols.append(next((part for part in parts if part in {"Open", "High", "Low", "Close", "Volume"}), parts[-1]))
            df = df.copy()
            df.columns = flat_cols
            self.df = df
        if "Volume" not in df.columns:
            df = df.copy()
            df["Volume"] = 0.0
            self.df = df
        missing = [k for k in ("Open", "High", "Low", "Close") if k not in df.columns]
        if missing:
            axp.text(0.5, 0.5, "Price data is missing required columns: " + ", ".join(missing),
                     transform=axp.transAxes, ha="center", va="center", color=RED, fontsize=11)
            axp.set_xticks([]); axp.set_yticks([])
            if axv is not None: axv.set_xticks([]); axv.set_yticks([])
            self.canvas.draw_idle()
            return
        n = len(df)
        xs = np.arange(n)
        o, h, l, c, v = (pd.to_numeric(df[k], errors="coerce").fillna(0).to_numpy(dtype=float) for k in ("Open", "High", "Low", "Close", "Volume"))
        fc = self.fc
        fwd = bool(fc and not fc["backtest"])
        total = n + (fc["h"] if fwd else 0)
        self.total_len = total
        self.all_times = list(df.index) + (list(fc["times"]) if fwd else [])
        self._map_import()
        _im = self._imp_m
        if _im is not None and _im["need_future"] > total - n:
            total = n + _im["need_future"]
            self.total_len = total
            self.all_times = list(df.index) + list(_im["ext"][:_im["need_future"]])

        scale = max(float(np.nanmax(h) - np.nanmin(l)), 1e-9)
        ctype = self.var_type.get()
        if ctype == "Candles":
            draw_candles(axp, xs, o, h, l, c, tiny=scale * 1.5e-4)
        else:
            axp.plot(xs, c, color=AMBER, lw=1.4, label="Close", zorder=3)
            if ctype == "Area":
                axp.fill_between(xs, c, float(np.nanmin(l)), color=AMBER, alpha=0.12, zorder=1)

        s = pd.Series(c)
        for var, win, color in ((self.var_sma20, 20, YELLOW), (self.var_sma50, 50, CYAN), (self.var_sma200, 200, MAGENTA)):
            if var.get() and n >= win:
                axp.plot(xs, s.rolling(win).mean().values, color=color, lw=1.0, label=f"SMA {win}", zorder=4)
        if self.var_bb.get() and n >= 20:
            m, sd = s.rolling(20).mean(), s.rolling(20).std()
            up, lo = (m + 2 * sd).values, (m - 2 * sd).values
            axp.plot(xs, up, color=DIM, lw=0.8, label="Boll(20,2)", zorder=4)
            axp.plot(xs, lo, color=DIM, lw=0.8, zorder=4)
            axp.fill_between(xs, lo, up, color=DIM, alpha=0.08, zorder=1)

        lows = np.full(total, np.nan)
        highs = np.full(total, np.nan)
        vols = np.full(total, np.nan)
        lows[:n], highs[:n], vols[:n] = l, h, v

        if fc:
            pos = fc["start"] + np.arange(fc["h"])
            m = fc["mean"]
            fo, fh, fl, fcl = (m[k].values.astype(float) for k in ("open", "high", "low", "close"))
            for pth in fc["paths"] if len(fc["paths"]) > 1 else []:
                axp.plot(pos, pth, color=CYAN, alpha=0.14, lw=0.8, zorder=2)
            axp.fill_between(pos, fc["p10"], fc["p90"], color=CYAN, alpha=0.18, lw=0, zorder=2, label="P10-P90")
            if fwd:
                draw_candles(axp, pos, fo, fh, fl, fcl, alpha=0.5, tiny=scale * 1.5e-4)
            line_x = np.concatenate([[fc["start"] - 1], pos])
            line_y = np.concatenate([[fc["last_close"]], fcl])
            axp.plot(line_x, line_y, color=CYAN, lw=1.8, ls="--", label=f"Kronos mean ({fc['model']})", zorder=5)
            axp.axvline(fc["start"] - 0.5, color=DIM, ls=":", lw=1)
            lows[pos] = np.fmin(lows[pos], np.minimum(fc["p10"], fl))
            highs[pos] = np.fmax(highs[pos], np.maximum(fc["p90"], fh))
            vols[pos] = np.fmax(vols[pos], m["volume"].values.astype(float))
            axp.text(fc["start"] - 0.2, 0.02, "BACKTEST >>" if fc["backtest"] else "FORECAST >>", transform=axp.get_xaxis_transform(),
                     color=CYAN, fontsize=8, fontweight="bold", va="bottom")

        imp_m = self._imp_m
        if imp_m is not None:
            ip, ic = imp_m["pos"], imp_m["close"]
            if imp_m["has_band"]:
                okb = np.isfinite(imp_m["p10"]) & np.isfinite(imp_m["p90"])
                if okb.any():
                    axp.fill_between(ip, imp_m["p10"], imp_m["p90"], where=okb, color=IMP, alpha=0.15, lw=0, zorder=2)
            if imp_m["has_ohlc"]:
                draw_candles(axp, ip, imp_m["open"], imp_m["high"], imp_m["low"], ic, width=0.5, alpha=0.5,
                             tiny=scale * 1.5e-4, up=IMP_UP, dn=IMP_DN)
            axp.plot(ip, ic, color=IMP, lw=1.8, marker="o" if len(ip) <= 80 else None, ms=3, zorder=6,
                     label=f"Imported: {self.imp_name[:28]}")
            lv, hv = ic.copy(), ic.copy()
            if imp_m["has_ohlc"]:
                lv, hv = np.fmin(lv, imp_m["low"]), np.fmax(hv, imp_m["high"])
            if imp_m["has_band"]:
                lv, hv = np.fmin(lv, imp_m["p10"]), np.fmax(hv, imp_m["p90"])
            lows[ip] = np.fmin(lows[ip], lv)
            highs[ip] = np.fmax(highs[ip], hv)
        self._lows, self._highs, self._vols = lows, highs, vols
        fig.text(0.012, 0.975, f"{self.symbol}   {self.df_interval}", color=AMBER, fontsize=12, fontweight="bold", va="center")
        if axp.get_legend_handles_labels()[0]:
            leg = axp.legend(loc="upper left", frameon=False, fontsize=8, ncol=6, bbox_to_anchor=(0.0, 1.0))
            for t in leg.get_texts():
                t.set_color(WHITE)
        axp.yaxis.set_major_formatter(FuncFormatter(lambda val, _p: fmt_price(val, self.symbol or "")))

        if axv is not None:
            vcol = [GREEN if cc >= oo else RED for cc, oo in zip(c, o)]
            axv.bar(xs, v, width=0.65, color=vcol, alpha=0.75, linewidth=0)
            if fc and np.nanmax(m["volume"].values) > 0:
                axv.bar(pos, m["volume"].values, width=0.65, color=CYAN, alpha=0.4, linewidth=0)
            axv.yaxis.set_major_formatter(FuncFormatter(lambda val, _p: fmt_big(val)))
            axv.text(0.006, 0.82, "VOLUME" if np.nanmax(v) > 0 else "NO VOLUME DATA", transform=axv.transAxes,
                     color=DIM, fontsize=8)
            axp.tick_params(labelbottom=False)
        axb = axv if axv is not None else axp
        axb.xaxis.set_major_formatter(FuncFormatter(self._fmt_x))
        axb.xaxis.set_major_locator(MaxNLocator(nbins=8, integer=True))

        if old_xlim:
            axp.set_xlim(old_xlim)
        else:
            axp.set_xlim(*self._default_xlim())
        self._rescale_y()
        self.canvas.draw_idle()

    def _default_xlim(self):
        n = len(self.df)
        fc = self.fc
        if fc and fc["backtest"]:
            left = max(-1, n - fc["h"] - 100)
        elif fc:
            left = max(-1, n - max(60, 160 - fc["h"]))
        else:
            left = max(-1, n - 160)
        if self._imp_m is not None and len(self._imp_m["pos"]):
            left = max(-1, min(left, int(self._imp_m["pos"].min()) - 15))
        return left - 0.5, self.total_len + 2

    def _rescale_y(self):
        if self.df is None or self.axp is None or len(self._lows) == 0:
            return
        x0, x1 = self.axp.get_xlim()
        i0 = max(0, int(math.floor(x0)))
        i1 = min(self.total_len - 1, int(math.ceil(x1)))
        if i1 < i0:
            return
        lo, hi = self._lows[i0:i1 + 1], self._highs[i0:i1 + 1]
        if np.isfinite(lo).any() and np.isfinite(hi).any():
            a, b = float(np.nanmin(lo)), float(np.nanmax(hi))
            pad = (b - a) * 0.07 or abs(b) * 0.01 or 1.0
            self.axp.set_ylim(a - pad, b + pad)
        if self.axv is not None:
            vv = self._vols[i0:i1 + 1]
            if np.isfinite(vv).any() and np.nanmax(vv) > 0:
                self.axv.set_ylim(0, float(np.nanmax(vv)) * 1.15)

    def reset_view(self):
        if self.df is None:
            return
        self.axp.set_xlim(*self._default_xlim())
        self._rescale_y()
        self.canvas.draw_idle()

    def show_all(self):
        if self.df is None:
            return
        self.axp.set_xlim(-1, self.total_len + 2)
        self._rescale_y()
        self.canvas.draw_idle()

    def save_png(self):
        if self.df is None:
            return
        path = filedialog.asksaveasfilename(defaultextension=".png", initialfile=f"{self.symbol}_chart.png",
                                            filetypes=[("PNG image", "*.png")])
        if path:
            self.fig.savefig(path, facecolor=self.fig.get_facecolor(), dpi=150)
            self.set_status(f"Chart saved to {path}", "ok")

    def _in_axes(self, e):
        return self.df is not None and e.inaxes is not None and e.inaxes in (self.axp, self.axv)

    def _on_scroll(self, e):
        if not self._in_axes(e) or e.xdata is None:
            return
        a, b = self.axp.get_xlim()
        f = 0.8 if e.button == "up" else 1.25
        x = e.xdata
        na, nb = x - (x - a) * f, x + (b - x) * f
        if f < 1 and nb - na < 8:
            return
        if f > 1 and nb - na > self.total_len * 3 + 60:
            return
        self.axp.set_xlim(na, nb)
        self._rescale_y()
        self.canvas.draw_idle()

    def _on_press(self, e):
        if not self._in_axes(e) or e.button != 1:
            return
        if getattr(e, "dblclick", False):
            self.reset_view()
            return
        self._pan = (e.x, self.axp.get_xlim())

    def _on_release(self, _e):
        if self._pan is not None:
            self._pan = None
            self._rescale_y()
            self.canvas.draw_idle()

    def _on_move(self, e):
        if self.df is None:
            return
        if self._pan is not None:
            if e.x is None:
                return
            x0, (a, b) = self._pan
            w = max(self.axp.get_window_extent().width, 1.0)
            dx = (e.x - x0) / w * (b - a)
            self.axp.set_xlim(a - dx, b - dx)
            self.canvas.draw_idle()
            return
        if not self._in_axes(e) or e.xdata is None:
            return
        txt = self._readout(int(round(e.xdata)))
        if txt:
            self.lbl_read.config(text=txt)

    def _readout(self, i):
        df, n, sym = self.df, len(self.df), self.symbol or ""
        if 0 <= i < n:
            r = df.iloc[i]
            prev = float(df["Close"].iloc[i - 1]) if i > 0 else float(r["Open"])
            chg = (float(r["Close"]) / prev - 1) * 100 if prev else 0.0
            return (f"{df.index[i]:%Y-%m-%d %H:%M}  O {fmt_price(r['Open'], sym)}  H {fmt_price(r['High'], sym)}  "
                    f"L {fmt_price(r['Low'], sym)}  C {fmt_price(r['Close'], sym)}  {chg:+.2f}%  V {fmt_big(r['Volume'])}")
        fc = self.fc
        if fc and not fc["backtest"] and n <= i < n + fc["h"]:
            k = i - n
            m = fc["mean"]
            return (f"FCST {fc['times'][k]:%Y-%m-%d %H:%M}  O {fmt_price(m['open'].iloc[k], sym)}  H {fmt_price(m['high'].iloc[k], sym)}  "
                    f"L {fmt_price(m['low'].iloc[k], sym)}  C {fmt_price(m['close'].iloc[k], sym)}  "
                    f"[P10 {fmt_price(fc['p10'][k], sym)}  P90 {fmt_price(fc['p90'][k], sym)}]")
        return ""


    # ==============================================================================
    # CATEGORY 10.18 :: KRONOS FORECASTING ENGINE
    # ==============================================================================
    # ------------------------------------------------------------------ Kronos forecasting
    def _write(self, widget, segments):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        for text, tag in segments:
            widget.insert("end", text, tag)
        widget.configure(state="disabled")

    def _clear_forecast_panel(self):
        self._write(self.txt_fc, [("Press RUN FORECAST (F3) to generate a Kronos forecast.\n", "k"),
                                  ("Experimental model output - not financial advice.", "k")])
        self.tree_fc.delete(*self.tree_fc.get_children())

    def clear_forecast(self):
        self.fc = None
        self._clear_forecast_panel()
        if self.df is not None:
            self.draw_chart()
        self.set_view(self._view)

    def _collect_params(self):
        try:
            p = dict(model=self.var_model.get(), device=self.var_device.get(), lookback=int(self.var_look.get()),
                     pred_len=int(self.var_hor.get()), T=float(self.var_T.get()), top_p=float(self.var_topp.get()),
                     paths=int(self.var_paths.get()), backtest=bool(self.var_bt.get()))
        except (tk.TclError, ValueError):
            raise ValueError("Forecast settings contain an invalid number.")
        if p["model"] not in MODELS:
            raise ValueError("Choose a Kronos model.")
        if p["lookback"] < 16 or p["pred_len"] < 1 or p["paths"] < 1:
            raise ValueError("Lookback must be >= 16, horizon >= 1 and paths >= 1.")
        if not (0.0 < p["top_p"] <= 1.0) or p["T"] <= 0:
            raise ValueError("Temperature must be > 0 and top-p must be in (0, 1].")
        return p

    def run_forecast(self):
        if self._fc_busy:
            self.set_status("A forecast is already running ...")
            return
        if self.df is None or self.symbol is None:
            self.set_status("Load a security first (type a ticker in the command line).", "err")
            return
        if not self.kronos_dir:
            self.set_status("Kronos folder not set - type KDIR to select it.", "err")
            self.pick_kronos_dir()
            if not self.kronos_dir:
                return
        try:
            p = self._collect_params()
        except ValueError as e:
            self.set_status(str(e), "err")
            return
        n_bars = len(self.df)
        need = 30 + (p["pred_len"] if p["backtest"] else 0)
        if n_bars < need:
            self.set_status(f"Need at least {need} bars of history (have {n_bars}). Choose a longer period.", "err")
            return
        df, interval, symbol = self.df.copy(), self.df_interval, self.symbol
        self._fc_busy = True
        self.btn_run.configure(state="disabled", text="RUNNING ...")
        self.show_tab("GP")
        self.set_status(f"Kronos: preparing {p['model']} ...")

        def ok(res):
            self._fc_busy = False
            self.btn_run.configure(state="normal", text="> RUN FORECAST")
            if symbol != self.symbol or self.df is None:
                return
            self.fc = res
            self.draw_chart()
            self._render_forecast(res)
            self.set_view("FORECAST")
            self.set_status(f"Forecast complete: {res['h']} bars, {res['nruns']} path(s), model {res['model']} on {res['device']}.", "ok")

        def err(e, tb):
            self._fc_busy = False
            self.btn_run.configure(state="normal", text="> RUN FORECAST")
            print(tb)
            self.set_status(f"Forecast failed: {e}", "err")
            messagebox.showerror(APP_NAME, f"Forecast failed:\n\n{e}")

        self.run_bg(lambda: self._forecast_job(df, interval, symbol, p), ok, err)

    def _import_kronos(self):
        if self._kronos is not None:
            return self._kronos
        kdir = self.kronos_dir
        if kdir not in sys.path:
            sys.path.insert(0, kdir)
        missing = [m for m in ("torch", "einops", "huggingface_hub", "safetensors") if importlib.util.find_spec(m) is None]
        if missing:
            req = os.path.join(kdir, "requirements.txt")
            self.post_status("Installing Kronos requirements (one-time, may take several minutes - see console) ...")
            if _pip(["-r", req] if os.path.isfile(req) else missing) != 0:
                raise RuntimeError("Could not install the Kronos requirements. Run 'pip install -r requirements.txt' "
                                   "inside the Kronos folder and try again.")
            importlib.invalidate_caches()
        try:
            mod = importlib.import_module("model")
            for name in ("Kronos", "KronosTokenizer", "KronosPredictor"):
                getattr(mod, name)
        except Exception as e:
            raise RuntimeError(f"Could not import Kronos from '{kdir}': {e}")
        self._kronos = mod
        return mod

    def _get_predictor(self, model_name, device_pref):
        km = self._import_kronos()
        import torch
        if device_pref == "auto":
            device = "cuda:0" if torch.cuda.is_available() else "cpu"
        else:
            device = device_pref
            if device.startswith("cuda") and not torch.cuda.is_available():
                raise RuntimeError("CUDA is not available on this machine. Set DEVICE to auto or cpu.")
        key = (model_name, device)
        if key in self.predictors:
            return self.predictors[key], device
        cfg = MODELS[model_name]
        self.post_status(f"Kronos: loading {model_name} (first run downloads weights from Hugging Face) ...")
        tokenizer = km.KronosTokenizer.from_pretrained(cfg["tokenizer"])
        model = km.Kronos.from_pretrained(cfg["model"])
        try:
            predictor = km.KronosPredictor(model, tokenizer, device=device, max_context=cfg["ctx"])
        except TypeError:
            predictor = km.KronosPredictor(model, tokenizer, max_context=cfg["ctx"])
        self.predictors[key] = predictor
        return predictor, device

    def _forecast_job(self, df, interval, symbol, p):
        predictor, device = self._get_predictor(p["model"], p["device"])
        max_ctx = MODELS[p["model"]]["ctx"]
        h = p["pred_len"]
        if p["backtest"]:
            ctx_df, actual = df.iloc[:-h], df.iloc[-h:]
            fut_idx = pd.DatetimeIndex(actual.index)
            start = len(df) - h
        else:
            ctx_df, actual = df, None
            fut_idx = future_timestamps(df.index, h, interval)
            start = len(df)
        lookback = min(p["lookback"], len(ctx_df), max_ctx)
        ctx = ctx_df.iloc[-lookback:]
        x_df = pd.DataFrame({
            "open": ctx["Open"].values, "high": ctx["High"].values, "low": ctx["Low"].values,
            "close": ctx["Close"].values, "volume": ctx["Volume"].values,
            "amount": ctx["Volume"].values * (ctx["Open"].values + ctx["High"].values + ctx["Low"].values + ctx["Close"].values) / 4.0,
        }).astype("float64")
        x_ts = pd.Series(pd.DatetimeIndex(ctx.index))
        y_ts = pd.Series(pd.DatetimeIndex(fut_idx))
        runs = []
        for i in range(p["paths"]):
            self.post_status(f"Kronos: sampling path {i + 1}/{p['paths']} on {device} ...")
            out = predictor.predict(df=x_df, x_timestamp=x_ts, y_timestamp=y_ts, pred_len=h,
                                    T=p["T"], top_p=p["top_p"], sample_count=1)
            runs.append(out[["open", "high", "low", "close", "volume"]].astype("float64").reset_index(drop=True))
        closes = np.array([r["close"].values for r in runs])
        mean = pd.DataFrame({k: np.mean([r[k].values for r in runs], axis=0)
                             for k in ("open", "high", "low", "close", "volume")}, index=fut_idx)
        mean["high"] = np.maximum.reduce([mean["high"].values, mean["open"].values, mean["close"].values])
        mean["low"] = np.minimum.reduce([mean["low"].values, mean["open"].values, mean["close"].values])
        last_close = float(ctx["Close"].iloc[-1])
        res = dict(symbol=symbol, interval=interval, model=p["model"], device=device, start=start, h=h,
                   times=fut_idx, mean=mean, paths=closes, p10=np.percentile(closes, 10, axis=0),
                   p90=np.percentile(closes, 90, axis=0), last_close=last_close, backtest=p["backtest"],
                   lookback=lookback, T=p["T"], top_p=p["top_p"], nruns=p["paths"],
                   prob_up=float(np.mean(closes[:, -1] > last_close)), metrics=None)
        if actual is not None:
            a = actual["Close"].values.astype(float)
            f = mean["close"].values
            prev_f = np.concatenate([[last_close], f[:-1]])
            prev_a = np.concatenate([[last_close], a[:-1]])
            res["metrics"] = dict(
                actual=a,
                mae=float(np.mean(np.abs(f - a))),
                mape=float(np.mean(np.abs(f - a) / np.abs(a)) * 100),
                step_dir=float(np.mean(np.sign(f - prev_f) == np.sign(a - prev_a)) * 100),
                end_dir=bool(np.sign(f[-1] - last_close) == np.sign(a[-1] - last_close)),
                coverage=float(np.mean((a >= res["p10"]) & (a <= res["p90"])) * 100),
                actual_end=float(a[-1]),
            )
        return res

    def _render_forecast(self, fc):
        sym = fc["symbol"]
        m = fc["mean"]
        end = float(m["close"].iloc[-1])
        chg = (end / fc["last_close"] - 1) * 100
        tag = "up" if chg > 0 else "dn" if chg < 0 else "v"
        bias = "BULLISH" if (chg > 0 and fc["prob_up"] >= 0.6) else "BEARISH" if (chg < 0 and fc["prob_up"] <= 0.4) else "NEUTRAL / MIXED"
        btag = "up" if bias == "BULLISH" else "dn" if bias == "BEARISH" else "a"
        segs = [
            ("BACKTEST (HOLD-OUT)\n" if fc["backtest"] else "FORECAST\n", "h"),
            ("MODEL      ", "k"), (f"{fc['model']} on {fc['device']}\n", "v"),
            ("CONTEXT    ", "k"), (f"{fc['lookback']} bars   HORIZON {fc['h']} bars ({fc['interval']})\n", "v"),
            ("SAMPLING   ", "k"), (f"{fc['nruns']} path(s)  T={fc['T']:.2f}  top-p={fc['top_p']:.2f}\n", "v"),
            ("-" * 44 + "\n", "k"),
            ("LAST CLOSE ", "k"), (f"{fmt_price(fc['last_close'], sym)}\n", "v"),
            ("FCST END   ", "k"), (f"{fmt_price(end, sym)}   ", "v"), (f"{chg:+.2f}%\n", tag),
            ("P10 / P90  ", "k"), (f"{fmt_price(fc['p10'][-1], sym)} / {fmt_price(fc['p90'][-1], sym)}\n", "v"),
            ("FCST HIGH  ", "k"), (f"{fmt_price(m['high'].max(), sym)}\n", "v"),
            ("FCST LOW   ", "k"), (f"{fmt_price(m['low'].min(), sym)}\n", "v"),
            ("PATHS UP   ", "k"), (f"{fc['prob_up'] * 100:.0f}% end above last close\n", "v"),
            ("MODEL BIAS ", "k"), (f"{bias}\n", btag),
        ]
        if fc["metrics"]:
            mt = fc["metrics"]
            segs += [("-" * 44 + "\n", "k"),
                     ("ACTUAL END ", "k"), (f"{fmt_price(mt['actual_end'], sym)}\n", "v"),
                     ("MAPE       ", "k"), (f"{mt['mape']:.2f}%   MAE {fmt_price(mt['mae'], sym)}\n", "v"),
                     ("DIRECTION  ", "k"), (f"{mt['step_dir']:.0f}% of steps, end {'CORRECT' if mt['end_dir'] else 'WRONG'}\n",
                                           "up" if mt["end_dir"] else "dn"),
                     ("P10-P90    ", "k"), (f"{mt['coverage']:.0f}% of actual closes inside band\n", "v")]
        self._write(self.txt_fc, segs)
        tf = self._tfmt
        tree = self.tree_fc
        tree.delete(*tree.get_children())
        if fc["metrics"]:
            tree["displaycolumns"] = ("t", "o", "h", "l")
            for cid, title in (("t", "TIME"), ("o", "FCST"), ("h", "ACTUAL"), ("l", "ERR %")):
                tree.heading(cid, text=title)
            a = fc["metrics"]["actual"]
            for i, ts in enumerate(fc["times"]):
                f = float(m["close"].iloc[i])
                err = (f / a[i] - 1) * 100
                tree.insert("", "end", values=(market_time(ts, sym, tf), fmt_price(f, sym), fmt_price(a[i], sym), f"{err:+.2f}", ""),
                            tags=("flat",))
        else:
            tree["displaycolumns"] = ("t", "o", "h", "l", "c")
            for cid, title in (("t", "TIME"), ("o", "OPEN"), ("h", "HIGH"), ("l", "LOW"), ("c", "CLOSE")):
                tree.heading(cid, text=title)
            prev = fc["last_close"]
            for i, ts in enumerate(fc["times"]):
                r = m.iloc[i]
                tag2 = "up" if r["close"] >= prev else "dn"
                prev = r["close"]
                tree.insert("", "end", values=(market_time(ts, sym, tf), fmt_price(r["open"], sym), fmt_price(r["high"], sym),
                                               fmt_price(r["low"], sym), fmt_price(r["close"], sym)), tags=(tag2,))

    def export_forecast(self):
        if not self.fc:
            self.set_status("No forecast to export - run one first.", "err")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile=f"{self.fc['symbol']}_kronos_forecast.csv",
                                            filetypes=[("CSV file", "*.csv")])
        if not path:
            return
        out = self.fc["mean"].copy()
        out["close_p10"] = self.fc["p10"]
        out["close_p90"] = self.fc["p90"]
        out.index.name = "timestamp"
        # Metadata lets this app restore the exact chart interval/period on re-import.
        with open(path, "w", encoding="utf-8", newline="") as meta_file:
            meta_file.write(f"# kronos_interval={self.fc.get('interval', self.var_int.get())};kronos_period={self.fc.get('period', self.var_per.get())};kronos_symbol={self.fc.get('symbol', self.symbol)}\n")
            out.to_csv(meta_file)
        self.set_status(f"Forecast exported to {path}", "ok")


    # ====================================================================================
    # ADD-ONS: watchlist reordering, floating chart tooltip, live panels, prediction import
    # ====================================================================================


    # ==============================================================================
    # CATEGORY 10.19 :: WATCHLIST REORDERING (buttons & drag-drop)
    # ==============================================================================
    # ---- watchlist reordering ---------------------------------------------------------
    def wl_move(self, delta):
        sel = self.tree_wl.selection()
        if not sel:
            self.set_status("Select a watchlist row first.", "err")
            return
        sym = sel[0]
        if sym not in self.watch:
            return
        i = self.watch.index(sym)
        j = i + delta
        if j < 0 or j >= len(self.watch):
            return
        self.watch[i], self.watch[j] = self.watch[j], self.watch[i]
        self.save()
        self._render_watch()
        self.tree_wl.selection_set(sym)
        self.tree_wl.see(sym)

    def _wl_press(self, e):
        iid = self.tree_wl.identify_row(e.y)
        self._wl_drag_iid = iid if iid in self.watch else None
        self._wl_dirty = False

    def _wl_drag(self, e):
        src = self._wl_drag_iid
        if not src:
            return
        target = self.tree_wl.identify_row(e.y)
        if not target or target == src or target not in self.watch:
            return
        self.tree_wl.move(src, "", self.tree_wl.index(target))
        self.watch = list(self.tree_wl.get_children())
        self._wl_dirty = True
        self.tree_wl.configure(cursor="fleur")

    def _wl_release(self, _e):
        self.tree_wl.configure(cursor="")
        if self._wl_dirty:
            self._wl_dirty = False
            self.save()
            self.set_status("Watchlist order saved.", "ok")
        self._wl_drag_iid = None


    # ==============================================================================
    # CATEGORY 10.20 :: CHART FLOATING TOOLTIP
    # ==============================================================================
    # ---- chart: floating data tooltip -------------------------------------------------
    def _ind_arrays(self):
        key = (id(self.df), len(self.df))
        if self._ind_cache is None or self._ind_cache[0] != key:
            s = self.df["Close"].astype(float)
            mid, sd = s.rolling(20).mean(), s.rolling(20).std()
            self._ind_cache = (key, {
                "sma20": mid.values, "sma50": s.rolling(50).mean().values, "sma200": s.rolling(200).mean().values,
                "bbm": mid.values, "bbu": (mid + 2 * sd).values, "bbl": (mid - 2 * sd).values})
        return self._ind_cache[1]

    def _tip_ensure(self):
        if self._tip is not None:
            return
        w = tk.Toplevel(self)
        w.withdraw()
        w.overrideredirect(True)
        try:
            w.attributes("-topmost", True)
        except Exception:
            pass
        w.configure(bg=ORANGE)
        t = tk.Text(w, bg="#0B0B0B", fg=WHITE, font=(FONT, 10), relief="flat", bd=0, padx=8, pady=5, wrap="none",
                    cursor="arrow", highlightthickness=0, width=30, height=6)
        t.pack(padx=1, pady=1)
        for tag, color, bold in (("k", DIM, False), ("v", WHITE, False), ("up", GREEN, True), ("dn", RED, True),
                                 ("a", AMBER, True), ("c", CYAN, True), ("p", IMP, True), ("y", YELLOW, False),
                                 ("m", MAGENTA, False)):
            t.tag_configure(tag, foreground=color, font=(FONT, 10, "bold" if bold else "normal"))
        self._tip, self._tip_txt = w, t

    def _tip_hide(self):
        if self._tip is not None and self._tip_vis:
            self._tip.withdraw()
            self._tip_vis = False

    def _tip_show(self, lines):
        self._tip_ensure()
        t = self._tip_txt
        t.configure(state="normal")
        t.delete("1.0", "end")
        width = 10
        for k, line in enumerate(lines):
            if k:
                t.insert("end", "\n")
            for text, tag in line:
                t.insert("end", text, tag)
            width = max(width, sum(len(x) for x, _ in line))
        t.configure(width=width + 1, height=len(lines), state="disabled")
        w = self._tip
        w.update_idletasks()
        px, py = self.winfo_pointerx(), self.winfo_pointery()
        tw, th = w.winfo_reqwidth(), w.winfo_reqheight()
        x, y = px + 18, py + 18
        if x + tw > w.winfo_screenwidth():
            x = px - tw - 18
        if y + th > w.winfo_screenheight():
            y = py - th - 18
        w.geometry(f"+{max(0, x)}+{max(0, y)}")
        if not self._tip_vis:
            w.deiconify()
            w.lift()
            self._tip_vis = True

    def _tip_on_move(self, e):
        if (self.df is None or self._pan is not None or e.inaxes is None or e.xdata is None
                or not self._in_axes(e)):
            self._tip_hide()
            return
        i = int(round(e.xdata))
        if i < 0 or i >= self.total_len or not self._tip_hit(e, i):
            self._tip_hide()
            return
        lines = self._tip_lines(i)
        if not lines:
            self._tip_hide()
            return
        self._tip_show(lines)

    def _tip_hit(self, e, i):
        """True when the pointer is on (or within a few pixels of) a candle, line, band or overlay at bar i."""
        df, n, fc, imp = self.df, len(self.df), self.fc, self._imp_m
        if e.inaxes is self.axv:
            return 0 <= i < n or (fc is not None and fc["start"] <= i < fc["start"] + fc["h"])
        rng = []
        if 0 <= i < n:
            r = df.iloc[i]
            if self.var_type.get() == "Candles":
                rng.append((float(r["Low"]), float(r["High"])))
            else:
                rng.append((float(r["Close"]), float(r["Close"])))
            ind = self._ind_arrays()
            for var, key in ((self.var_sma20, "sma20"), (self.var_sma50, "sma50"), (self.var_sma200, "sma200")):
                if var.get() and np.isfinite(ind[key][i]):
                    rng.append((float(ind[key][i]),) * 2)
            if self.var_bb.get() and np.isfinite(ind["bbu"][i]):
                rng += [(float(ind["bbu"][i]),) * 2, (float(ind["bbl"][i]),) * 2]
        if fc is not None and fc["start"] <= i < fc["start"] + fc["h"]:
            k, mm = i - fc["start"], fc["mean"]
            rng.append((float(fc["p10"][k]), float(fc["p90"][k])))
            if fc["backtest"]:
                rng.append((float(mm["close"].iloc[k]),) * 2)
            else:
                rng.append((float(mm["low"].iloc[k]), float(mm["high"].iloc[k])))
        if imp is not None and i in imp["lookup"]:
            k = imp["lookup"][i]
            vals = [imp["close"][k]]
            for key in ("open", "high", "low", "p10", "p90"):
                if imp[key] is not None:
                    vals.append(imp[key][k])
            vals = [v for v in vals if np.isfinite(v)]
            if vals:
                rng.append((float(min(vals)), float(max(vals))))
        tol = 11
        for lo, hi in rng:
            y0 = self.axp.transData.transform((i, lo))[1]
            y1 = self.axp.transData.transform((i, hi))[1]
            if np.isnan(y0) or np.isnan(y1):
                continue
            if min(y0, y1) - tol <= e.y <= max(y0, y1) + tol:
                return True
        return False

    def _tip_lines(self, i):
        df, n, fc, imp = self.df, len(self.df), self.fc, self._imp_m
        sym, iv = self.symbol or "", self.df_interval
        tfull = "%a %d %b %Y" if iv in ("1d", "1wk", "1mo") else "%a %d %b %Y  %H:%M"
        P = lambda v: fmt_price(v, sym)
        L = []
        if i < n:
            r = df.iloc[i]
            prev = float(df["Close"].iloc[i - 1]) if i > 0 else float(r["Open"])
            chg = (float(r["Close"]) / prev - 1) * 100 if prev else 0.0
            tag = "up" if chg > 0 else "dn" if chg < 0 else "v"
            L.append([(sym + "  ", "a"), (market_time(df.index[i], self.symbol, tfull), "k")])
            L.append([("O ", "k"), (f"{P(r['Open'])}   ", "v"), ("H ", "k"), (P(r["High"]), "v")])
            L.append([("L ", "k"), (f"{P(r['Low'])}   ", "v"), ("C ", "k"), (P(r["Close"]), tag)])
            L.append([("CHG ", "k"), (f"{chg:+.2f}%   ", tag), ("VOL ", "k"), (fmt_big(r["Volume"]), "v")])
            ind = self._ind_arrays()
            for var, key, label, tg in ((self.var_sma20, "sma20", "SMA20", "y"), (self.var_sma50, "sma50", "SMA50", "c"),
                                        (self.var_sma200, "sma200", "SMA200", "m")):
                if var.get() and np.isfinite(ind[key][i]):
                    L.append([(f"{label:<7}", "k"), (P(ind[key][i]), tg)])
            if self.var_bb.get() and np.isfinite(ind["bbu"][i]):
                L.append([("BOLL    ", "k"), (f"{P(ind['bbu'][i])} / {P(ind['bbm'][i])} / {P(ind['bbl'][i])}", "v")])
        elif i < len(self.all_times):
            L.append([(sym + "  ", "a"), (market_time(self.all_times[i], self.symbol, tfull), "k"), ("  (future)", "k")])
        if fc is not None and fc["start"] <= i < fc["start"] + fc["h"]:
            k, mm = i - fc["start"], fc["mean"]
            c_ = float(mm["close"].iloc[k])
            if i >= n:
                L.append([("KRONOS FORECAST", "c")])
                L.append([("O ", "k"), (f"{P(mm['open'].iloc[k])}   ", "v"), ("H ", "k"), (P(mm["high"].iloc[k]), "v")])
                L.append([("L ", "k"), (f"{P(mm['low'].iloc[k])}   ", "v"), ("C ", "k"), (P(c_), "c")])
                d = (c_ / fc["last_close"] - 1) * 100 if fc["last_close"] else 0.0
                L.append([("vs last close ", "k"), (f"{d:+.2f}%", "up" if d > 0 else "dn" if d < 0 else "v")])
            else:
                L.append([("KRONOS (backtest) ", "c"), (f"C {P(c_)}", "v")])
                if fc.get("metrics"):
                    a = float(fc["metrics"]["actual"][k])
                    d = (c_ / a - 1) * 100 if a else 0.0
                    L.append([("error vs actual ", "k"), (f"{d:+.2f}%", "up" if d > 0 else "dn" if d < 0 else "v")])
            L.append([("P10 ", "k"), (f"{P(fc['p10'][k])}   ", "v"), ("P90 ", "k"), (P(fc["p90"][k]), "v")])
        if imp is not None and i in imp["lookup"]:
            k = imp["lookup"][i]
            c_ = float(imp["close"][k])
            L.append([("IMPORTED ", "p"), (f"C {P(c_)}", "v")])
            if imp["has_ohlc"]:
                L.append([("  O ", "k"), (f"{P(imp['open'][k])}  ", "v"), ("H ", "k"), (f"{P(imp['high'][k])}  ", "v"),
                          ("L ", "k"), (P(imp["low"][k]), "v")])
            if imp["has_band"] and np.isfinite(imp["p10"][k]) and np.isfinite(imp["p90"][k]):
                L.append([("  P10 ", "k"), (f"{P(imp['p10'][k])}   ", "v"), ("P90 ", "k"), (P(imp["p90"][k]), "v")])
            if i < n:
                a = float(df["Close"].iloc[i])
                d = (c_ / a - 1) * 100 if a else 0.0
                L.append([("  error vs actual ", "k"), (f"{d:+.2f}%", "up" if d > 0 else "dn" if d < 0 else "v")])
            elif len(df):
                a = float(df["Close"].iloc[-1])
                d = (c_ / a - 1) * 100 if a else 0.0
                L.append([("  vs last close ", "k"), (f"{d:+.2f}%", "up" if d > 0 else "dn" if d < 0 else "v")])
        return L


    # ==============================================================================
    # CATEGORY 10.21 :: RIGHT PANEL VIEW SWITCHING
    # ==============================================================================
    # ---- right panel: view switching (LIVE / FORECAST / COMPARE) ------------------------
    def _set_table(self, titles):
        cols = ("t", "o", "h", "l", "c")[:len(titles)]
        self.tree_fc["displaycolumns"] = cols
        for cid, title in zip(cols, titles):
            self.tree_fc.heading(cid, text=title)
        self.tree_fc.delete(*self.tree_fc.get_children())

    def set_view(self, name):
        self._view = name
        for k, b in self._view_btns.items():
            b.configure(bg=ORANGE if k == name else "#262626", fg="#000000" if k == name else AMBER)
        if name == "VOLATILITY":
            self._show_volatility_preview()
        elif name == "LIVE":
            self._restore_right_standard_widgets()
            self._render_live()
        elif name == "FORECAST":
            self._restore_right_standard_widgets()
            if self.fc:
                self._render_forecast(self.fc)
            else:
                self._set_table(("TIME", "OPEN", "HIGH", "LOW", "CLOSE"))
                self._clear_forecast_panel()
        else:
            self._restore_right_standard_widgets()
            self._render_compare()

    def _after_load_hook(self, new_symbol):
        self._live_stats, self._live_bars, self._live_time = {}, None, None
        if new_symbol:
            self.imp_df, self.imp_name, self._imp_m, self._imp_key = None, "", None, None
        self._tip_hide()
        self.set_view("LIVE")
        self._live_refresh()


    # ==============================================================================
    # CATEGORY 10.22 :: LIVE DATA PANEL
    # ==============================================================================
    # ---- LIVE panel ---------------------------------------------------------------------
    def _live_loop(self):
        try:
            self._live_refresh()
        except Exception:
            traceback.print_exc()
        self.after(LIVE_REFRESH_MS, self._live_loop)

    def _live_refresh(self):
        if self.symbol is None or self.df is None:
            return
        sym, iv = self.symbol, self.df_interval
        if self._live_busy == (sym, iv):
            return
        self._live_busy = (sym, iv)

        def job():
            t = yf.Ticker(sym)
            try:
                fi = t.fast_info
            except Exception:
                fi = None

            def g(*keys):
                for k in keys:
                    try:
                        v = fi[k]
                        if v is not None and not (isinstance(v, float) and math.isnan(v)):
                            return float(v)
                    except Exception:
                        continue
                return None

            stats = {"last": g("last_price", "lastPrice"),
                     "prev": g("previous_close", "previousClose", "regular_market_previous_close"),
                     "open": g("open"), "high": g("day_high", "dayHigh"), "low": g("day_low", "dayLow"),
                     "vol": g("last_volume", "lastVolume"),
                     "avgvol": g("three_month_average_volume", "threeMonthAverageVolume", "ten_day_average_volume"),
                     "yh": g("year_high", "yearHigh"), "yl": g("year_low", "yearLow")}
            try:
                bars = fetch_history(sym, LIVE_PERIOD.get(iv, "1mo"), iv).tail(60)
            except Exception:
                bars = None
            return stats, bars

        def ok(res):
            if self._live_busy == (sym, iv):
                self._live_busy = None
            if sym != self.symbol or iv != self.df_interval:
                return
            stats, bars = res
            self._live_stats = stats
            if bars is not None and len(bars):
                self._live_bars = bars
            self._live_time = dt.datetime.now()
            last, prev = stats.get("last"), stats.get("prev")
            if last and prev:
                self.quote = (last, last - prev, (last / prev - 1) * 100)
                self.update_header()
            if self._view == "LIVE":
                self._render_live()

        def err(e, tb):
            if self._live_busy == (sym, iv):
                self._live_busy = None
            print(tb)

        self.run_bg(job, ok, err)

    def _render_live(self):
        if self.df is None or self.symbol is None:
            self._set_table(("TIME", "CLOSE", "CHG%", "VOLUME"))
            self._write(self.txt_fc, [("Load a security to see live data.", "k")])
            return
        sym, df, st, iv = self.symbol, self.df, (self._live_stats or {}), self.df_interval
        P = lambda v: fmt_price(v, sym)
        sign_tag = lambda v: "up" if (v or 0) > 0 else "dn" if (v or 0) < 0 else "v"
        day = df[df.index.normalize() == df.index[-1].normalize()]
        last = st.get("last") or (self.quote[0] if self.quote else float(df["Close"].iloc[-1]))
        prev = st.get("prev")
        if not prev and self.quote:
            prev = last - self.quote[1]
        chg = (last - prev) if prev else None
        pct = (last / prev - 1) * 100 if prev else None
        opn = st.get("open") or float(day["Open"].iloc[0])
        dh = st.get("high") or float(day["High"].max())
        dl = st.get("low") or float(day["Low"].min())
        vol = st.get("vol") or float(day["Volume"].sum())
        avgv = st.get("avgvol")
        yh, yl = st.get("yh"), st.get("yl")
        if (yh is None or yl is None) and (df.index[-1] - df.index[0]).days >= 300:
            # Use an explicit calendar-year offset rather than a generic NumPy timedelta unit.
            cutoff = df.index[-1] - pd.DateOffset(years=1)
            yr = df[df.index >= cutoff]
            yh, yl = float(yr["High"].max()), float(yr["Low"].min())
        ind = compute_indicators(df)
        asof = market_time(self._live_time, self.symbol, "%H:%M:%S") if self._live_time else "loading ..."
        sep = "-" * 44 + "\n"
        S = [("LIVE SNAPSHOT", "h"), (f"   as of {asof}\n", "k"), (sep, "k"),
             ("LAST     ", "k"), (P(last), "v"),
             ((f"  {chg:+,.2f}  {pct:+.2f}%\n" if chg is not None else "\n"), sign_tag(chg)),
             ("OPEN     ", "k"), (P(opn), "v"), ("  PREV ", "k"), (P(prev) + "\n" if prev else "--\n", "v"),
             ("DAY      ", "k"), (f"{P(dl)} - {P(dh)}\n", "v"),
             ("52W      ", "k"), ((f"{P(yl)} - {P(yh)}\n" if yh and yl else "--\n"), "v"),
             ("VOLUME   ", "k"), (fmt_big(vol), "v"), ("  AVG ", "k"), (fmt_big(avgv) + "\n" if avgv else "--\n", "v"),
             (f"-- INDICATORS ({iv} bars) ".ljust(44, "-") + "\n", "k")]
        score, count = 0, 0
        rsi = ind["rsi"]
        if rsi is None:
            S += [("RSI(14)  ", "k"), ("--\n", "v")]
        else:
            lab, tg = ("OVERBOUGHT", "dn") if rsi > 70 else ("OVERSOLD", "up") if rsi < 30 else ("NEUTRAL", "a")
            S += [("RSI(14)  ", "k"), (f"{rsi:.1f}  ", "v"), (lab + "\n", tg)]
            score += 1 if rsi > 50 else -1
            count += 1
        mh = ind["macd_hist"]
        if mh is None:
            S += [("MACD     ", "k"), ("--\n", "v")]
        else:
            S += [("MACD     ", "k"), (f"hist {mh:+.2f}  ", "v"),
                  (("BULLISH" if mh > 0 else "BEARISH") + "\n", "up" if mh > 0 else "dn")]
            score += 1 if mh > 0 else -1
            count += 1
        S += [("SMA20/50/200  ", "k")]
        for w in (20, 50, 200):
            sv = ind[f"sma{w}"]
            if sv is None:
                S += [("-- ", "k")]
            else:
                above = last >= sv
                S += [(("ABOVE " if above else "BELOW "), "up" if above else "dn")]
                score += 1 if above else -1
                count += 1
        S += [("\n", "v")]
        S += [("VOLATIL  ", "k"), ((f"{ind['vol_sd']:.2f}% per bar (20-bar sd)\n" if ind["vol_sd"] is not None else "--\n"), "v")]
        S += [("ATR(14)  ", "k"), ((f"{P(ind['atr'])}  ({ind['atr_pct']:.2f}% of price)\n" if ind["atr"] is not None else "--\n"), "v")]
        if yh and yl and yh > yl:
            S += [("RANGE    ", "k"), (f"{(last - yl) / (yh - yl) * 100:.0f}% of 52-week range\n", "v")]
        else:
            S += [("RANGE    ", "k"), ("--\n", "v")]
        S += [(sep, "k")]
        if count:
            lean = "BULLISH LEAN" if score >= 0.6 * count else "BEARISH LEAN" if score <= -0.6 * count else "MIXED"
            S += [("SIGNAL   ", "k"), (f"{score:+d} of {count}   ", "v"),
                  (lean + "\n", "up" if "BULL" in lean else "dn" if "BEAR" in lean else "a")]
        else:
            S += [("SIGNAL   ", "k"), ("not enough data\n", "v")]
        S += [("Indicators only - not financial advice.", "k")]
        self._write(self.txt_fc, S)
        # live tape: latest bars, newest first
        self._set_table(("TIME", "CLOSE", "CHG%", "VOLUME"))
        bars = self._live_bars if (self._live_bars is not None and len(self._live_bars)) else df.tail(60)
        b = bars.tail(40)
        closes, opens, vols, idx = b["Close"].values, b["Open"].values, b["Volume"].values, b.index
        for k in range(len(b) - 1, -1, -1):
            pc = closes[k - 1] if k > 0 else opens[k]
            ch = (closes[k] / pc - 1) * 100 if pc else 0.0
            tag = "up" if ch > 0 else "dn" if ch < 0 else "flat"
            self.tree_fc.insert("", "end", values=(market_time(idx[k], self.symbol, self._tfmt), P(closes[k]), f"{ch:+.2f}%",
                                                   fmt_big(vols[k]), ""), tags=(tag,))


    # ==============================================================================
    # CATEGORY 10.23 :: PREDICTION IMPORT & COMPARE
    # ==============================================================================
    # ---- prediction import --------------------------------------------------------------
    def _map_import(self):
        imp, df = self.imp_df, self.df
        if imp is None or df is None or imp.empty or len(df) < 2:
            self._imp_m, self._imp_key = None, None
            return None
        iv = self.df_interval
        key = (id(imp), id(df), len(df), iv)
        if key == self._imp_key:
            return self._imp_m
        idx = pd.DatetimeIndex(df.index)
        n = len(idx)
        its = pd.DatetimeIndex(imp.index)
        if iv in ("1d", "1wk", "1mo"):
            its = its.normalize()
        sp = idx.to_series().diff().median()
        if pd.isna(sp) or sp <= pd.Timedelta(0):
            sp = pd.Timedelta(days=1)
        tol_ns = int(sp.total_seconds() * 0.6 * 1e9)
        ext = idx[:0]
        if its.max() > idx[-1]:
            k = 256
            while True:
                ext = future_timestamps(idx, k, iv)
                if ext[-1] >= its.max() or k >= 8192:
                    break
                k *= 2
        full = idx.append(ext) if len(ext) else idx
        full_i, its_i = full.as_unit("ns").asi8, its.as_unit("ns").asi8
        j = np.searchsorted(full_i, its_i)
        j0, j1 = np.clip(j - 1, 0, len(full_i) - 1), np.clip(j, 0, len(full_i) - 1)
        d0, d1 = np.abs(its_i - full_i[j0]), np.abs(full_i[j1] - its_i)
        best, dist = np.where(d0 <= d1, j0, j1), np.minimum(d0, d1)
        okm = dist <= tol_ns
        self._imp_key = key
        if not okm.any():
            self._imp_m = None
            return None
        sub = imp.iloc[np.flatnonzero(okm)].copy()
        sub["pos"] = best[okm]
        sub = sub.groupby("pos").last()
        pos = sub.index.values.astype(int)
        col = lambda name: sub[name].values.astype(float) if name in sub.columns else None
        self._imp_m = dict(
            pos=pos, close=col("close"), open=col("open"), high=col("high"), low=col("low"),
            p10=col("p10"), p90=col("p90"),
            has_ohlc=all(c in sub.columns for c in ("open", "high", "low")),
            has_band=("p10" in sub.columns and "p90" in sub.columns),
            need_future=int(max(0, pos.max() - (n - 1))), ext=ext, full=full, times=full[pos],
            mapped=len(pos), total=len(imp), lookup={int(p): k for k, p in enumerate(pos)})
        return self._imp_m

    def import_prediction(self):
        if self.df is None:
            self.set_status("Load a security first, then import a prediction file.", "err")
            return
        path = filedialog.askopenfilename(title="Import predictions (.csv)",
                                          filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            imp = read_prediction_csv(path)
            metadata = {}
            with open(path, "r", encoding="utf-8-sig", errors="ignore") as mf:
                first = mf.readline().strip()
            if first.startswith("#"):
                for part in first[1:].split(";"):
                    if "=" in part:
                        k, v = part.strip().split("=", 1)
                        metadata[k.strip().lower()] = v.strip()
            iv = metadata.get("kronos_interval")
            if iv not in INTERVAL_PERIODS:
                diffs = imp.index.to_series().diff().dropna().dt.total_seconds()
                med = float(diffs.median()) if len(diffs) else 86400
                iv = ("1m" if med < 120 else "5m" if med < 420 else "15m" if med < 1200
                      else "30m" if med < 2700 else "1h" if med < 7200
                      else "1d" if med < 5 * 86400 else "1wk" if med < 25 * 86400 else "1mo")
            per = metadata.get("kronos_period")
            if per not in INTERVAL_PERIODS.get(iv, []):
                # Period cannot be reliably inferred from forecast timestamps alone.
                # Pick the smallest supported history window that comfortably covers the prediction span.
                span_days = max(1, (imp.index.max() - imp.index.min()).days)
                choices = INTERVAL_PERIODS[iv]
                target = {"1m": "1d", "5m": "5d", "15m": "5d", "30m": "5d",
                          "1h": "1mo", "1d": "1y", "1wk": "2y", "1mo": "5y"}.get(iv, DEFAULT_PERIOD[iv])
                per = target if target in choices else DEFAULT_PERIOD[iv]
            meta_symbol = metadata.get("kronos_symbol", "")
        except Exception as e:
            self.set_status(f"Import failed: {e}", "err")
            messagebox.showerror(APP_NAME, f"Could not import the file:\n\n{e}")
            return
        # If a native Kronos export carries interval/period metadata, restore it exactly.
        # For third-party CSVs, infer interval from timestamp spacing and use a compatible period.
        if iv in INTERVAL_PERIODS:
            self.var_int.set(iv)
            self.cb_per.configure(values=INTERVAL_PERIODS[iv])
            self.var_per.set(per if per in INTERVAL_PERIODS[iv] else DEFAULT_PERIOD[iv])
        file_sym = meta_symbol or (os.path.basename(path).upper().split("_KRONOS")[0] if "_KRONOS" in os.path.basename(path).upper() else "")
        self._import_path = path
        self._import_row_count = len(imp)
        self._import_expected_symbol = file_sym
        self.imp_df, self.imp_name, self._imp_key = imp, os.path.basename(path), None
        self.show_tab("GP")
        if self.symbol and file_sym and file_sym != self.symbol.upper():
            if messagebox.askyesno(APP_NAME, f"The prediction file appears to be for {file_sym}, while the chart shows {self.symbol}. Load {file_sym} first?"):
                self.load_symbol(file_sym)
                self.after(250, self._wait_for_import_chart)
                return
        self._finish_prediction_import()
        return

    def _finish_prediction_import(self):
        if self.symbol and self.df is not None and (self.df_interval != self.var_int.get() or getattr(self, "_loaded_period", None) != self.var_per.get()):
            # Reload price history at the newly selected interval/period before mapping.
            self.load_symbol(self.symbol)
            self.after(250, self._wait_for_import_chart)
        else:
            self._complete_prediction_import()

    def _wait_for_import_chart(self):
        expected = getattr(self, "_import_expected_symbol", "")
        if self.df is None or (expected and self.symbol != expected) or self.df_interval != self.var_int.get() or getattr(self, "_loaded_period", None) != self.var_per.get():
            self.after(250, self._wait_for_import_chart)
            return
        self._complete_prediction_import()

    def _complete_prediction_import(self):
        self._imp_key = None
        self.draw_chart()
        m = self._imp_m
        imp = self.imp_df
        path = getattr(self, "_import_path", self.imp_name)
        if m is None:
            messagebox.showwarning(
                APP_NAME,
                f"The file was read ({len(imp)} rows, {imp.index[0]:%Y-%m-%d %H:%M} to {imp.index[-1]:%Y-%m-%d %H:%M}) "
                f"but none of its timestamps line up with the loaded chart "
                f"({self.df.index[0]:%Y-%m-%d} to {self.df.index[-1]:%Y-%m-%d}, interval {self.df_interval}).\n\n"
                f"Load the same security with the same interval the prediction was made on "
                f"(for example 1d for daily forecasts) and a period that covers those dates, then import again.")
            self.imp_df, self.imp_name = None, ""
            self.draw_chart()
            self.set_view(self._view)
            return
        note = ""
        stem = os.path.basename(path).upper().split("_KRONOS")[0] if "_KRONOS" in path.upper() else ""
        if stem and self.symbol and stem != self.symbol.upper():
            note = f"  (file name suggests {stem}, chart is {self.symbol})"
        self.set_view("COMPARE")
        self.set_status(f"Imported {self.imp_name}: {m['mapped']} of {len(self.imp_df)} rows mapped onto the chart.{note}", "ok")

    def clear_import(self):
        if self.imp_df is None:
            self.set_status("No imported prediction to clear.")
            return
        self.imp_df, self.imp_name, self._imp_m, self._imp_key = None, "", None, None
        if self.df is not None:
            self.draw_chart(keep_view=True)
        self.set_view(self._view)
        self.set_status("Imported prediction removed.", "ok")

    def _compare_stats(self):
        m, df = self._imp_m, self.df
        n = len(df)
        pos, pred = m["pos"], m["close"]
        ov = pos < n
        stats = {"future": int((~ov).sum()), "n": 0}
        if ov.any():
            a = df["Close"].values[pos[ov]].astype(float)
            f = pred[ov]
            good = np.isfinite(a) & np.isfinite(f) & (a != 0)
            a, f = a[good], f[good]
            if len(a):
                err = f / a - 1.0
                stats.update(n=int(len(a)), mae=float(np.mean(np.abs(f - a))), mape=float(np.mean(np.abs(err)) * 100),
                             bias=float(np.mean(err) * 100))
                if len(a) >= 2:
                    stats["step_dir"] = float(np.mean(np.sign(np.diff(f)) == np.sign(np.diff(a))) * 100)
                if len(a) >= 3 and np.std(f) > 0 and np.std(a) > 0:
                    stats["corr"] = float(np.corrcoef(f, a)[0, 1])
                if m["has_band"]:
                    p10, p90 = m["p10"][ov][good], m["p90"][ov][good]
                    fin = np.isfinite(p10) & np.isfinite(p90)
                    if fin.any():
                        stats["cover"] = float(np.mean((a[fin] >= p10[fin]) & (a[fin] <= p90[fin])) * 100)
        return stats

    def _render_compare(self):
        self._set_table(("TIME", "PRED", "ACTUAL", "ERR %"))
        if self.imp_df is None:
            self._write(self.txt_fc, [("NO PREDICTION IMPORTED\n\n", "h"),
                                      ("Press IMPORT CSV (chart tab, under the\n", "v"),
                                      ("chart) or type IMPORT in the command bar\n", "v"),
                                      ("and choose a predictions .csv file, for\n", "v"),
                                      ("example one saved earlier with EXPORT CSV.\n\n", "v"),
                                      ("It is drawn in pink next to the real prices\n", "k"),
                                      ("and compared with them here.", "k")])
            return
        if self.df is None:
            return
        m = self._map_import()
        if m is None:
            self._write(self.txt_fc, [("IMPORT DOES NOT LINE UP\n\n", "h"),
                                      ("The file's dates do not match the loaded\n", "v"),
                                      ("chart. Use the same interval / period the\n", "v"),
                                      ("prediction was made for.", "v")])
            return
        sym, df, n = self.symbol, self.df, len(self.df)
        P = lambda v: fmt_price(v, sym)
        st = self._compare_stats()
        cols = [c for c, k in (("open", "open"), ("high", "high"), ("low", "low"), ("close", "close")) if m[k] is not None]
        if m["has_band"]:
            cols.append("p10/p90")
        sep = "-" * 44 + "\n"
        S = [("IMPORTED PREDICTION\n", "h"),
             ("FILE     ", "k"), (self.imp_name[:34] + "\n", "p"),
             ("ROWS     ", "k"), (f"{m['total']} in file, {m['mapped']} on chart\n", "v"),
             ("RANGE    ", "k"), (f"{m['times'][0]:%Y-%m-%d} to {m['times'][-1]:%Y-%m-%d}\n", "v"),
             ("COLUMNS  ", "k"), (" ".join(cols) + "\n", "v"), (sep, "k")]
        if st["n"]:
            S += [(f"VS ACTUAL  ({st['n']} overlapping bars)\n", "a"),
                  ("MAE      ", "k"), (f"{P(st['mae'])}   MAPE {st['mape']:.2f}%\n", "v"),
                  ("BIAS     ", "k"), (f"{st['bias']:+.2f}%  (+ = predicts too high)\n", "up" if st["bias"] > 0 else "dn")]
            S += [("DIRECTION", "k"), ((f" {st['step_dir']:.0f}% of steps correct\n" if "step_dir" in st else " --\n"), "v")]
            S += [("CORREL   ", "k"), ((f" {st['corr']:.3f}\n" if "corr" in st else " --\n"), "v")]
            if "cover" in st:
                S += [("INSIDE   ", "k"), (f" {st['cover']:.0f}% of actuals within P10-P90\n", "v")]
        else:
            S += [("No overlap with real bars yet - the whole\n", "k"), ("prediction lies in the future.\n", "k")]
        S += [(sep, "k"), ("FUTURE   ", "k"), (f"{st['future']} point(s) not yet verifiable\n", "v")]
        last_pred, last_close = float(m["close"][-1]), float(df["Close"].iloc[-1])
        d = (last_pred / last_close - 1) * 100 if last_close else 0.0
        S += [("LAST PRED ", "k"), (P(last_pred) + "  ", "v"), (f"{d:+.2f}% vs last close", "up" if d > 0 else "dn" if d < 0 else "v")]
        self._write(self.txt_fc, S)
        for k, p in enumerate(m["pos"]):
            pred = float(m["close"][k])
            if p < n:
                a = float(df["Close"].iloc[p])
                err = (pred / a - 1) * 100 if a else 0.0
                vals = (market_time(m["times"][k], self.symbol, self._tfmt), P(pred), P(a), f"{err:+.2f}", "")
            else:
                vals = (market_time(m["times"][k], self.symbol, self._tfmt), P(pred), "future", "", "")
            self.tree_fc.insert("", "end", values=vals, tags=("flat",))



# ==============================================================================
# CATEGORY 11 :: PROGRAM ENTRY POINT
# ==============================================================================
def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    app = Terminal()
    app.mainloop()


if __name__ == "__main__":
    main()