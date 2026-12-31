"""Publication-aware native COT context adapter; no invented cross positions."""
from pathlib import Path
import pandas as pd

SOURCE = 'https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalSpecialAnnouncements/index.htm'
# Latest December 9 update supersedes the earlier November shutdown schedule.
DELAYED = dict(zip(
    ['2025-09-30','2025-10-07','2025-10-14','2025-10-21','2025-10-28','2025-11-04',
     '2025-11-10','2025-11-18','2025-11-25','2025-12-02','2025-12-09','2025-12-16','2025-12-23','2025-01-07'],
    ['2025-11-19','2025-11-21','2025-11-25','2025-12-02','2025-12-05','2025-12-09',
     '2025-12-10','2025-12-12','2025-12-15','2025-12-17','2025-12-19','2025-12-23','2025-12-29','2025-01-13']))

def dated_frame(frame):
    frame = frame.copy()
    frame['release_evidence'] = 'source timestamp; assumed flag retained'
    frame['release_source'] = ''
    for report, release in DELAYED.items():
        mask = pd.to_datetime(frame.report_date).dt.strftime('%Y-%m-%d') == report
        stamp = pd.Timestamp(release+' 15:30', tz='America/New_York').tz_convert('UTC').isoformat()
        frame.loc[mask, 'publication_ts'] = stamp
        # Release day documented; intraday time uses standard scheduled time, not observed receipt.
        frame.loc[mask, 'publication_assumed'] = 1
        frame.loc[mask, 'release_evidence'] = 'documented release day; scheduled 15:30 Eastern'
        frame.loc[mask, 'release_source'] = SOURCE
    return frame

def currency_mapping(symbol):
    if len(symbol) != 6:
        raise ValueError('FX currency pair required')
    base, quote = symbol[:3], symbol[3:]
    if quote == 'USD' and base in {'EUR','GBP','JPY','CHF','CAD','AUD','NZD'}:
        return base, False
    if base == 'USD' and quote in {'EUR','GBP','JPY','CHF','CAD','AUD','NZD'}:
        return quote, True
    raise ValueError('Cross-pair COT needs a defined normalized two-currency adapter; raw contract counts cannot be subtracted')

def native_context(symbol, source_dir, output_dir, *, allow_assumed=False):
    """Returns context for native S5; imports institutional dependencies only on use."""
    from data.cot_series import load_cot_csv
    from core.schemas import AssetClass
    currency, invert = currency_mapping(symbol)
    raw = pd.read_csv(Path(source_dir)/f'{currency}_tff_combined.csv')
    frame = dated_frame(raw)
    assumed = pd.to_numeric(frame.publication_assumed, errors='raise').fillna(1).astype(bool)
    if assumed.any() and not allow_assumed:
        raise ValueError('COT actual publication timestamps remain unverified; exploratory allow_assumed must be explicit')
    if invert:
        frame[['longs','shorts']] = frame[['shorts','longs']].to_numpy()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir/f'{symbol}_cot.csv'
    frame.to_csv(target, index=False)
    series = load_cot_csv(target, str(frame.market.iloc[0]), 'leveraged_funds',
                          instrument_id=symbol, asset_class=AssetClass.FX)
    return {'cot':series}, {'currency':currency, 'inverted':invert,
            'publication_assumed_rows':int(assumed.sum()), 'exploratory':bool(assumed.any()),
            'dated_file':str(target), 'release_corrections_source':SOURCE}
