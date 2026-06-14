<div align="center">
  <img src="heatmap_2021-11-14_2026-06-13_heatmap.jpg" alt="Bitcoin output value heatmap">
</div>

# not_money

Visualize the full distribution of Bitcoin transaction output values since Taproot activation.

## What it does

`not_money.py` connects to a local Bitcoin Core node, reads every raw block, and builds a daily histogram of transaction output values — from dust to 1 BTC. The result is saved to `results.npz`.

`make_heatmap.py` loads `results.npz` and renders a heatmap with days on the x-axis and output value on the y-axis, coloured by output count.

## Requirements

- Python 3.8+
- `numpy` and `matplotlib`
- A fully synced Bitcoin Core node running with `server=1`

Install dependencies:
```
pip install numpy matplotlib
```

## Usage

**Step 1 — collect the data:**
```
python3 not_money.py
```

By default this collects from the Taproot activation block (November 14, 2021) through yesterday. It will take several hours for a full run. Progress is printed every 10 blocks.

To collect a specific date range:
```
python3 not_money.py --start-day 2024-01-01 --end-day 2024-12-31
```

Options:
```
--start-day YYYY-MM-DD   First day to include (default: 2021-11-14)
--end-day   YYYY-MM-DD   Last day to include  (default: yesterday)
--rpchost   HOST         Bitcoin Core RPC host (default: 127.0.0.1)
--rpcport   PORT         Bitcoin Core RPC port (default: 8332)
--rpcuser   USER         RPC username (default: read from bitcoin.conf)
--rpcpassword PASS       RPC password (default: read from bitcoin.conf)
--datadir   PATH         Path to Bitcoin data directory
```

**Step 2 — plot the heatmap:**
```
python3 make_heatmap.py
```

The image is saved as `results_heatmap.png` and opened automatically.

## Output

`results.npz` contains:
- `outputs` — shape `(days, 201)` int64 array of output counts per day per value bin
- `day_dates` — array of ISO date strings
- `bin_edges_sats` — 201 log-spaced bin edges from 100 sats to 100,000,000 sats (1 BTC)

Column 0 is the zero-sat bucket (OP_RETURN outputs etc.). Columns 1–200 are log-spaced between 100 sats and 1 BTC. Outputs above 1 BTC are excluded.
