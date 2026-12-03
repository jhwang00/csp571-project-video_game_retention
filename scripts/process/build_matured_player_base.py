"""Build the matured player base CSV from SteamIDX and FronkonGames.

Derived from sections 8 and 9 of 02_explore_steamidx.ipynb.
Run from the project root: uv run python scripts/process/build_matured_player_base.py
"""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

try:
    from video_game_retention.config import DATABASE_PATH, PROJECT_ROOT
except ImportError:
    from src.video_game_retention.config import DATABASE_PATH, PROJECT_ROOT


def build_matured_player_base(
    database_path=DATABASE_PATH,
    fronkon_path=PROJECT_ROOT / 'data' / 'semi_processed' / 'fronkongames_steam-games.csv',
    output_path=PROJECT_ROOT / 'data' / 'semi_processed' / 'matured_player_base.csv',
    start_date='2026-10-01',
    end_date='2026-11-20',
    min_coverage=90,
    min_span_days=30,
):
    """Filter overlapping games by coverage and aggregate eligible observations."""
    start_date = pd.to_datetime(start_date, utc=True).normalize()
    end_date = pd.to_datetime(end_date, utc=True).normalize()
    window_days = (end_date - start_date).days + 1
    if not 0 <= min_coverage <= 100 or min_span_days < 1:
        raise ValueError('Coverage must be between 0 and 100; span must be positive.')
    if window_days < min_span_days:
        raise ValueError('Shared window is shorter than the minimum actual span.')

    # 1. Load source data (read-only database connection).
    fronkon_df = pd.read_csv(fronkon_path)
    database_uri = Path(database_path).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(database_uri, uri=True)) as conn:
        history_df = pd.read_sql_query(
            'SELECT app_id, observed_at, players FROM player_history', conn
        )

    history_df['observed_at'] = pd.to_datetime(history_df['observed_at'], utc=True)
    history_df['date'] = history_df['observed_at'].dt.normalize()

    # 2. Keep games present in both datasets.
    fronkon_ids = set(fronkon_df['AppID'].dropna().astype(int))
    history_ids = set(history_df['app_id'].dropna().astype(int))
    overlap_ids = history_ids & fronkon_ids
    overlap_history_df = history_df.loc[history_df['app_id'].isin(overlap_ids)].copy()

    # Diagnostics only: preserve notebook behavior without dropping observations.
    print('Missing values in overlapping history:')
    print(overlap_history_df.isna().sum().to_string())
    print('Duplicate game-date observations:', overlap_history_df.duplicated(['app_id', 'date']).sum())
    print('Negative player counts:', (overlap_history_df['players'] < 0).sum())

    # 3. Select the inclusive UTC date window and compute coverage.
    window_df = overlap_history_df.loc[
        overlap_history_df['date'].between(start_date, end_date)
    ].copy()
    window_coverage = pd.DataFrame({'app_id': sorted(overlap_ids)}, dtype='int64')
    window_stats = (
        window_df.groupby('app_id')
        .agg(observed_days=('date', 'nunique'), first_date=('date', 'min'),
             last_date=('date', 'max'))
        .reset_index()
    )
    window_coverage = window_coverage.merge(window_stats, on='app_id', how='left')
    window_coverage['observed_days'] = window_coverage['observed_days'].fillna(0).astype(int)
    window_coverage['expected_days'] = window_days
    window_coverage['missing_days'] = window_days - window_coverage['observed_days']
    window_coverage['coverage_pct'] = 100 * window_coverage['observed_days'] / window_days
    window_coverage['actual_span_days'] = (
        (window_coverage['last_date'] - window_coverage['first_date']).dt.days + 1
    ).fillna(0).astype(int)

    # 4. Apply eligibility criteria.
    eligible_games = window_coverage.loc[
        (window_coverage['coverage_pct'] >= min_coverage)
        & (window_coverage['actual_span_days'] >= min_span_days)
    ].copy()
    window_df = window_df.loc[window_df['app_id'].isin(eligible_games['app_id'])]

    # 5. Aggregate available observations, not imputed calendar days.
    player_summary = (
        window_df.groupby('app_id')
        .agg(last_date=('observed_at', 'max'), avg_players=('players', 'mean'))
        .reset_index()
    )
    player_summary['last_date'] = player_summary['last_date'].dt.strftime('%Y-%m-%d')
    player_summary['avg_players'] = player_summary['avg_players'].round(2)

    # 6. Export the game-level dataset.
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    player_summary.to_csv(output_path, index=False)
    print(f'Window: {start_date.date()} to {end_date.date()} ({window_days} days)')
    print(f'Minimum coverage: {min_coverage}% | Minimum span: {min_span_days} days')
    print(f'SteamIDX games with history: {len(history_ids)}')
    print(f'Overlapping games: {len(overlap_ids)}')
    print(f'Eligible games: {len(eligible_games)}')
    if overlap_ids:
        print(f'Eligible fraction of overlapping games: {len(eligible_games) / len(overlap_ids):.2%}')
    print(f'Saved {len(player_summary)} games to {output_path}')
    return player_summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=DATABASE_PATH)
    parser.add_argument('--fronkon', type=Path, default=PROJECT_ROOT / 'data' / 'semi_processed' / 'fronkongames_steam-games.csv')
    parser.add_argument('--output', type=Path, default=PROJECT_ROOT / 'data' / 'semi_processed' / 'matured_player_base.csv')
    parser.add_argument('--start-date', default='2026-10-01')
    parser.add_argument('--end-date', default='2026-11-20')
    parser.add_argument('--min-coverage', type=float, default=90)
    parser.add_argument('--min-span-days', type=int, default=30)
    args = parser.parse_args()
    build_matured_player_base(args.database, args.fronkon, args.output,
                              args.start_date, args.end_date, args.min_coverage,
                              args.min_span_days)


if __name__ == '__main__':
    main()
