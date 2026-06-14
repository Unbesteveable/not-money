"""
make_heatmap.py — Heatmap of Bitcoin output value distribution (no RDTS filtering).

Usage:
  python3 make_heatmap.py bip110_heatmap_2021-11-14_2026-06-13.npz
  python3 make_heatmap.py          # auto-detects most recent .npz
"""

import glob
import os
import platform
import subprocess
import sys
from bisect import bisect_right

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.colors import Normalize


BG = '#0d0d0d'


def find_npz():
    if os.path.exists('results.npz'):
        return 'results.npz'
    files = sorted(glob.glob('*.npz'))
    if not files:
        print("ERROR: results.npz not found. Run not_money.py first.")
        sys.exit(1)
    return files[-1]


def val_to_row(sat_val, bin_edges_list, n_log_bins):
    if sat_val <= 0:
        return 0
    return min(bisect_right(bin_edges_list, sat_val), n_log_bins)


def main():
    npz_path = sys.argv[1] if len(sys.argv) > 1 else find_npz()
    print(f"Loading {npz_path} ...")

    d          = np.load(npz_path)
    data       = d['outputs']            # (num_days, 201)
    day_dates  = d['day_dates']
    bin_edges  = d['bin_edges_sats']     # (201,) log-spaced edges

    num_days, n_bins = data.shape
    n_log_bins = n_bins - 1              # 200
    bin_edges_list = bin_edges.tolist()

    # Transpose to (bins, days) for imshow with origin='lower'
    W = data.T   # (201, num_days)

    W_plot = W.astype(float)

    vmin = 0.0
    vmax = float(np.percentile(W_plot[1:][W_plot[1:] > 0], 99))   # 99th pct of log-bin cells

    Y_MAX_SATS = 20_000_000   # 0.2 BTC
    y_top = val_to_row(Y_MAX_SATS, bin_edges_list, n_log_bins)

    # Only include cells up to y_top in the vmax calculation
    W_visible = W_plot[1:y_top + 1]
    nz = W_visible[W_visible > 0]
    vmax = float(np.percentile(nz, 99)) if nz.size > 0 else 1.0

    # Y-tick positions and labels
    y_tick_defs = [
        (0,            '0 sat'),
        (1_000,        '1k sat'),
        (10_000,       '10k sat'),
        (100_000,      '100k sat'),
        (1_000_000,    '0.01 BTC'),
        (10_000_000,   '0.1 BTC'),
    ]
    y_pos  = [val_to_row(v, bin_edges_list, n_log_bins) for v, _ in y_tick_defs]
    y_lbls = [lbl for _, lbl in y_tick_defs]

    # X-ticks: one label per year (Jan 1)
    x_tick_pos  = []
    x_tick_lbls = []
    for i, d_str in enumerate(day_dates):
        if d_str[5:] == '01-01':
            x_tick_pos.append(i)
            x_tick_lbls.append(d_str[:4])

    plt.style.use('dark_background')
    fig, ax = plt.subplots(figsize=(16, 12), facecolor=BG, constrained_layout=True)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)

    im = ax.imshow(
        W_plot,
        aspect='auto',
        origin='lower',
        cmap='inferno',
        norm=Normalize(vmin=0, vmax=vmax),
        interpolation='nearest',
        extent=[-0.5, num_days - 0.5, -0.5, n_log_bins + 0.5],
    )

    ax.set_yticks(y_pos)
    ax.set_yticklabels(y_lbls, fontsize=24, color='white')
    ax.set_ylim(-0.5, y_top + 0.5)
    ax.set_xticks(x_tick_pos)
    ax.set_xticklabels(x_tick_lbls, fontsize=24, color='white')
    ax.set_ylabel('Bitcoin Sent', color='white', fontsize=32)
    ax.set_xlabel('Year', color='white', fontsize=32)
    ax.tick_params(axis='both', colors='white', length=6)
    for spine in ax.spines.values():
        spine.set_edgecolor('#2a2a2a')
    ax.axhline(y=0.5, color='#444444', linewidth=0.8, linestyle='--')

    cbar = fig.colorbar(im, ax=ax, orientation='vertical',
                        fraction=0.018, pad=0.01)
    cbar.set_label('Output count (linear)', color='white', fontsize=32, labelpad=8)
    cbar.ax.tick_params(colors='white', labelsize=24)
    cbar.ax.yaxis.set_major_formatter(
        plt.FuncFormatter(lambda x, _: f'{x/1000:.0f}k' if x >= 1000 else f'{x:.0f}')
    )
    plt.setp(cbar.ax.get_yticklabels(), color='white')

    fig.suptitle(
        'On-chain Transactions since 2022',
        color='white', fontsize=32, fontweight='bold',
    )

    outpng = npz_path.replace('.npz', '_heatmap.png')
    fig.savefig(outpng, dpi=150, facecolor=BG, bbox_inches='tight')
    print(f"Image saved to: {outpng}")
    return outpng


if __name__ == '__main__':
    outpng = main()
    system = platform.system()
    if system == 'Darwin':
        subprocess.run(['open', outpng])
    elif system == 'Linux':
        subprocess.run(['xdg-open', outpng])
    else:
        subprocess.run(['start', outpng], shell=True)
