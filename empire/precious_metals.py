"""Dated qualitative context only; never an input to grades, orders or correlations."""
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from html import escape

ALIASES = {
    'gold': {'GOLD', 'XAUUSD', 'GC', 'MGC'},
    'silver': {'SILVER', 'XAGUSD', 'SI', 'SIL'},
    'platinum': {'PLATINUM', 'XPTUSD', 'PL'},
    'palladium': {'PALLADIUM', 'XPDUSD', 'PA'},
}

def metal_for(symbol):
    symbol = symbol.upper().split(':')[-1].replace('_', '').removesuffix('1!')
    return next((metal for metal, aliases in ALIASES.items() if symbol in aliases), None)

def timestamp(value):
    value = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('Fundamentals timestamps must include timezone')
    return value.astimezone(timezone.utc)

def precious_metals_context(symbols, decision_time, path):
    result = {'source': 'Kitco', 'usage': 'support_only', 'instruments': {}, 'gaps': []}
    try:
        payload = json.loads(Path(os.environ.get('SCANNER_METALS_FILE', path)).read_text(encoding='utf-8'))
        if payload['schema_version'] != '1.0':
            raise ValueError('Unsupported metals schema')
        decision = timestamp(decision_time)
        retrieved = timestamp(payload['retrieved_at'])
        result['policy'] = payload['policy']
        result['retrieved_at'] = payload['retrieved_at']
        for symbol in symbols:
            metal = metal_for(symbol)
            if metal is None:
                continue
            rows = []
            for article in payload['articles']:
                if metal not in article['metals']:
                    continue
                published = timestamp(article['published_at'])
                if max(retrieved, published) > decision:
                    rows.append({'status': 'unavailable_at_decision'})
                    continue
                age = (decision - published).total_seconds() / 86400
                rows.append(dict(article, age_days=round(age, 2),
                                 status='stale' if age > article['max_age_days'] else 'current'))
            result['instruments'][symbol] = rows or [{'status': 'missing',
                'summary': payload.get('coverage_gaps', {}).get(metal, 'No verified coverage.')}]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result['instruments'] = {}
        result['gaps'].append({'reason': type(exc).__name__})
    return result

def context_html(context):
    if not context:
        return ''
    text = ['<h2>Precious metals fundamental support</h2>',
            '<p>'+escape(context.get('policy', 'Support only; technicals take priority.'))+'</p>']
    for symbol, rows in context.get('instruments', {}).items():
        for row in rows:
            text.append('<p><b>'+escape(symbol)+'</b> ['+escape(row['status'])+'] '+
                        escape(row.get('summary', 'Not available at decision time.'))+
                        (' <a href="'+escape(row['url'], quote=True)+'">Kitco '+escape(row['published_at'])+'</a>' if row.get('url') else '')+'</p>')
    if context.get('gaps'):
        text.append('<p>Fundamental coverage unavailable: '+escape(str(context['gaps']))+'</p>')
    return ''.join(text)
