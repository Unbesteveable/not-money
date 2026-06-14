"""
not_money.py — Collect Bitcoin output value distributions from raw block data.

Connects to a local Bitcoin Core node and builds a daily histogram of transaction
output values, saved to results.npz for plotting with make_heatmap.py.

By default, data is collected from the Taproot activation block (709,632 —
November 14, 2021) through yesterday (the most recent complete UTC day).
Use --start-day and/or --end-day to narrow or shift the range.

Histogram layout — 201 columns per day:
  column 0       : zero-sat outputs (OP_RETURN etc.)
  columns 1–200  : log-spaced from 100 sats to 1 BTC
  non-zero values < 100 sats clip into column 1
  values > 1 BTC are excluded

Requires: numpy, a running Bitcoin Core node with server=1.

Usage:
  python3 not_money.py
  python3 not_money.py --start-day 2024-01-01
  python3 not_money.py --start-day 2024-01-01 --end-day 2024-12-31
"""

import argparse
import base64
import http.client
import numpy as np
import os
import platform
import sys
from bisect import bisect_right
from time import time as now
from datetime import datetime, timezone, date, timedelta
from binascii import unhexlify
from io import BytesIO
from json import loads as json_loads, dumps as json_dumps
from struct import unpack


# ===========================================================================
# RPC connection
# ===========================================================================

def _find_data_dir():
    system = platform.system()
    if system == 'Darwin':
        return os.path.expanduser('~/Library/Application Support/Bitcoin')
    elif system == 'Windows':
        return os.path.join(os.environ.get('APPDATA', ''), 'Bitcoin')
    else:
        return os.path.expanduser('~/.bitcoin')

_KNOWN_COOKIE_DIRS = [
    '/embassy-data/package-data/volumes/bitcoin/data/.bitcoin',
    '/embassy-data/package-data/volumes/bitcoind/data/.bitcoin',
    '/home/umbrel/umbrel/app-data/bitcoin/data/.bitcoin',
    '/home/umbrel/umbrel/data/app-data/bitcoin/data/.bitcoin',
    '/opt/umbrel-os/app-data/bitcoin/data/.bitcoin',
    '/mnt/hdd/bitcoin', '/mnt/hdd/.bitcoin',
    '/mnt/storage/bitcoin', '/opt/mynode/bitcoin',
]

def _find_bitcoin_dir():
    for d in _KNOWN_COOKIE_DIRS:
        if os.path.exists(os.path.join(d, '.cookie')) or \
           os.path.exists(os.path.join(d, 'bitcoin.conf')):
            return d
    for root in ['/embassy-data', '/mnt', '/opt', '/home', '/srv', '/var/lib']:
        if not os.path.isdir(root):
            continue
        try:
            for dirpath, _dirs, filenames in os.walk(root):
                if '.cookie' in filenames or 'bitcoin.conf' in filenames:
                    return dirpath
        except PermissionError:
            continue
    return None

def setup_rpc(data_dir=None, rpchost=None, rpcport=None, rpcuser=None, rpcpassword=None):
    if data_dir is None:
        data_dir = _find_data_dir()
        if not os.path.exists(os.path.join(data_dir, '.cookie')) and \
           not any(os.path.exists(os.path.join(data_dir, n))
                   for n in ('bitcoin.conf', 'bitcoin_rw.conf')):
            found = _find_bitcoin_dir()
            if found:
                data_dir = found
    conf_path = None
    for name in ('bitcoin.conf', 'bitcoin_rw.conf'):
        p = os.path.join(data_dir, name)
        if os.path.exists(p):
            conf_path = p
            break
    if not conf_path:
        print(f"ERROR: Cannot find bitcoin.conf in {data_dir}")
        sys.exit(1)
    conf = {}
    with open(conf_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            conf[k.strip()] = v.strip().strip('"')
    cget     = conf.get
    rpc_user = rpcuser     or cget('rpcuser')
    rpc_pass = rpcpassword or cget('rpcpassword')
    rpc_host = rpchost     or cget('rpcconnect', '127.0.0.1')
    rpc_port = rpcport     or int(cget('rpcport', '8332'))
    cookie_path = cget('rpccookiefile', os.path.join(data_dir, '.cookie'))
    _host = [rpc_host]
    _conn = [None]

    def rpc(method, *params):
        u, p = rpc_user, rpc_pass
        if not u or not p:
            try:
                with open(cookie_path) as f:
                    u, p = f.read().strip().split(':', 1)
            except Exception as e:
                print(f"ERROR: cannot read RPC cookie at {cookie_path}: {e}")
                print("Make sure your Bitcoin node is running.")
                sys.exit(1)
        auth    = base64.b64encode(f'{u}:{p}'.encode()).decode()
        headers = {'Content-Type': 'application/json',
                   'Authorization': f'Basic {auth}'}
        payload = json_dumps({'jsonrpc': '1.0', 'id': 'not_money',
                              'method': method, 'params': list(params)})
        for attempt in range(3):
            try:
                if _conn[0] is None:
                    _conn[0] = http.client.HTTPConnection(_host[0], rpc_port, timeout=60)
                _conn[0].request('POST', '/', payload, headers)
                resp = _conn[0].getresponse()
                data = json_loads(resp.read())
                if data.get('error'):
                    raise RuntimeError(data['error'])
                return data['result']
            except Exception:
                _conn[0] = None
                if attempt == 2:
                    raise

    try:
        rpc('getblockcount')
    except Exception:
        pass
    try:
        rpc('getblockcount')
    except Exception:
        print("ERROR: cannot connect to Bitcoin node via RPC.")
        print("Make sure bitcoind or bitcoin-qt is running with server=1.")
        sys.exit(1)
    return rpc


# ===========================================================================
# Block / date helpers
# ===========================================================================

_hash_cache = {}
_ts_cache   = {}

def _get_block_hash(height, rpc):
    if height not in _hash_cache:
        _hash_cache[height] = rpc('getblockhash', height)
    return _hash_cache[height]

def _get_block_timestamp(height, rpc):
    if height not in _ts_cache:
        h = _get_block_hash(height, rpc)
        raw = unhexlify(rpc('getblockheader', h, False))
        _ts_cache[height] = unpack('<I', raw[68:72])[0]
    return _ts_cache[height]

def _get_raw_block(height, rpc):
    return unhexlify(rpc('getblock', _get_block_hash(height, rpc), 0))

def _find_first_block_on_or_after(ts, chain_height, rpc):
    lo, hi = 0, chain_height
    while lo < hi:
        mid = (lo + hi) // 2
        if _get_block_timestamp(mid, rpc) < ts:
            lo = mid + 1
        else:
            hi = mid
    return lo

def _find_last_block_before(ts, chain_height, rpc):
    lo, hi = 0, chain_height
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _get_block_timestamp(mid, rpc) < ts:
            lo = mid
        else:
            hi = mid - 1
    return lo

def date_range_to_blocks(start_date, end_date, chain_height, rpc):
    start_ts = int(datetime(start_date.year, start_date.month, start_date.day,
                            tzinfo=timezone.utc).timestamp())
    end_ts   = int(datetime(end_date.year, end_date.month, end_date.day,
                            tzinfo=timezone.utc).timestamp()) + 86_400
    print(f"Searching for blocks between {start_date} and {end_date} ...", flush=True)
    start_block = _find_first_block_on_or_after(start_ts, chain_height, rpc)
    end_block   = _find_last_block_before(end_ts, chain_height, rpc)
    if start_block > chain_height:
        print(f"ERROR: No blocks found on or after {start_date}"); sys.exit(1)
    if end_block < start_block:
        print(f"ERROR: No blocks found on or before {end_date}"); sys.exit(1)
    start_actual = datetime.fromtimestamp(_get_block_timestamp(start_block, rpc), tz=timezone.utc).date()
    end_actual   = datetime.fromtimestamp(_get_block_timestamp(end_block,   rpc), tz=timezone.utc).date()
    print(f"  Start: block {start_block:,}  ({start_actual})")
    print(f"  End:   block {end_block:,}  ({end_actual})")
    return start_block, end_block


# ===========================================================================
# Histogram constants and bin mapping
# ===========================================================================

LOW_SAT      = 100
HIGH_SAT     = 100_000_000   # 1 BTC
NUM_LOG_BINS = 200
TOTAL_BINS   = NUM_LOG_BINS + 1   # column 0 = zero-sat bucket


def _make_bin_edges():
    return np.logspace(np.log10(LOW_SAT), np.log10(HIGH_SAT), NUM_LOG_BINS + 1)


def _value_to_bin(sats, edges):
    if sats <= 0:
        return 0
    if sats > HIGH_SAT:
        return None
    return max(1, min(bisect_right(edges, sats), NUM_LOG_BINS))


# ===========================================================================
# Block parser
# ===========================================================================

def _read_varint(buf):
    b = buf.read(1)[0]
    if b < 0xfd: return b
    if b == 0xfd: return unpack('<H', buf.read(2))[0]
    if b == 0xfe: return unpack('<I', buf.read(4))[0]
    return unpack('<Q', buf.read(8))[0]


def scan_block(block_data, day_idx, hist, bin_edges):
    buf = BytesIO(block_data)
    rd  = buf.read
    sk  = buf.seek
    rd(80)   # block header

    n_out    = 0
    tx_count = _read_varint(buf)

    for _ in range(tx_count):
        rd(4)   # version

        marker = rd(1)[0]
        if marker == 0x00:
            rd(1); segwit = True
        else:
            sk(-1, 1); segwit = False

        in_count = _read_varint(buf)
        for _ in range(in_count):
            rd(36)
            rd(_read_varint(buf))
            rd(4)

        out_count = _read_varint(buf)
        for _ in range(out_count):
            value = unpack('<q', rd(8))[0]
            rd(_read_varint(buf))   # scriptPubKey (skip)
            b = _value_to_bin(value, bin_edges)
            if b is not None:
                hist[day_idx, b] += 1
                n_out += 1

        if segwit:
            for _ in range(in_count):
                for _ in range(_read_varint(buf)):
                    rd(_read_varint(buf))

        rd(4)   # locktime

    return n_out


# ===========================================================================
# CLI
# ===========================================================================

def _parse_date(s):
    try:
        return date(*map(int, s.split('-')))
    except Exception:
        print(f"ERROR: invalid date '{s}', expected YYYY-MM-DD"); sys.exit(1)


TAPROOT_ACTIVATION = date(2021, 11, 14)   # block 709,632


def main():
    parser = argparse.ArgumentParser(
        description=(
            'Collect Bitcoin transaction output value histogram from raw block data '
            'and save to results.npz for plotting with make_heatmap.py.\n\n'
            'By default, collects from the Taproot activation date (2021-11-14) '
            'through yesterday (the most recent complete UTC day). '
            'Use --start-day and/or --end-day to override either end of the range.'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add = parser.add_argument
    add('--start-day',   type=_parse_date, metavar='YYYY-MM-DD',
        help='First day to include (default: 2021-11-14, Taproot activation)')
    add('--end-day',     type=_parse_date, metavar='YYYY-MM-DD',
        help='Last day to include (default: yesterday)')
    add('--rpchost',     type=str,  help='Bitcoin Core RPC host (default: 127.0.0.1)')
    add('--rpcport',     type=int,  help='Bitcoin Core RPC port (default: 8332)')
    add('--rpcuser',     type=str,  help='RPC username (default: read from bitcoin.conf)')
    add('--rpcpassword', type=str,  help='RPC password (default: read from bitcoin.conf)')
    add('--datadir',     type=str,  help='Path to Bitcoin data directory')
    args = parser.parse_args()

    start_date = args.start_day or TAPROOT_ACTIVATION
    end_date   = args.end_day   or date.today() - timedelta(days=1)

    if start_date > end_date:
        print(f"ERROR: --start-day ({start_date}) must be on or before --end-day ({end_date})")
        sys.exit(1)

    print("Connecting to Bitcoin node ...", flush=True)
    rpc = setup_rpc(
        data_dir=args.datadir,   rpchost=args.rpchost,
        rpcport=args.rpcport,    rpcuser=args.rpcuser,
        rpcpassword=args.rpcpassword,
    )
    chain_height = rpc('getblockcount')
    print(f"  Connected. Chain height: {chain_height:,}\n")

    start_block, end_block = date_range_to_blocks(start_date, end_date, chain_height, rpc)

    hist_start = datetime.fromtimestamp(_get_block_timestamp(start_block, rpc), tz=timezone.utc).date()
    hist_end   = datetime.fromtimestamp(_get_block_timestamp(end_block,   rpc), tz=timezone.utc).date()
    num_days   = (hist_end - hist_start).days + 1

    bin_edges    = _make_bin_edges().tolist()
    bin_edges_np = np.array(bin_edges)
    hist         = np.zeros((num_days, TOTAL_BINS), dtype=np.int64)

    total_blocks = end_block - start_block + 1
    print(f"Analyzing {total_blocks:,} blocks ({start_block:,} – {end_block:,})")
    print(f"Days: {hist_start} – {hist_end}  ({num_days} day{'s' if num_days != 1 else ''})")
    print(f"\n{'Block':>9}  {'Progress':>8}  {'Outputs':>12}")
    print("-" * 38)

    t0      = now()
    cum_out = 0

    for height in range(start_block, end_block + 1):
        ts      = _get_block_timestamp(height, rpc)
        day_idx = (datetime.fromtimestamp(ts, tz=timezone.utc).date() - hist_start).days
        day_idx = max(0, min(day_idx, num_days - 1))

        cum_out += scan_block(_get_raw_block(height, rpc), day_idx, hist, bin_edges)

        if height % 10 == 0 or height == end_block:
            done = height - start_block + 1
            pct  = done / total_blocks * 100
            print(f"{height:>9,}  {pct:>7.1f}%  {cum_out:>12,}", flush=True)

    elapsed = now() - t0

    day_dates = np.array([(hist_start + timedelta(days=i)).isoformat()
                          for i in range(num_days)])
    np.savez(
        'results.npz',
        outputs        = hist,
        day_dates      = day_dates,
        bin_edges_sats = bin_edges_np,
    )

    print()
    print("=" * 50)
    print(f"  Blocks   : {start_block:,} – {end_block:,}  ({total_blocks:,} blocks)")
    print(f"  Days     : {hist_start} – {hist_end}  ({num_days} days)")
    print(f"  Outputs  : {cum_out:,}")
    print(f"  Elapsed  : {elapsed:.1f}s")
    print(f"  Saved to : results.npz")
    print("=" * 50)
    print()
    print("Run  python3 make_heatmap.py  to plot the results.")
    print()


if __name__ == '__main__':
    main()
