"""Normalização de datas brasileiras explícitas."""
import re
import unicodedata
from datetime import date

DATE_FIELDS = {'data_documento', 'assinatura', 'pagamento', 'vigencia_inicio', 'vigencia_fim'}
MONTHS = dict(zip('janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split(), range(1, 13)))
SMALL = ['zero', 'um', 'dois', 'tres', 'quatro', 'cinco', 'seis', 'sete', 'oito', 'nove',
         'dez', 'onze', 'doze', 'treze', 'quatorze', 'quinze', 'dezesseis', 'dezessete', 'dezoito', 'dezenove']
TENS = ['', '', 'vinte', 'trinta', 'quarenta', 'cinquenta', 'sessenta', 'setenta', 'oitenta', 'noventa']
HUNDREDS = ['', 'cento', 'duzentos', 'trezentos', 'quatrocentos', 'quinhentos', 'seiscentos', 'setecentos', 'oitocentos', 'novecentos']


def number_words(number):
    if number < 20:
        return SMALL[number]
    if number == 100:
        return 'cem'
    if number < 1000:
        divisor, names = (10, TENS) if number < 100 else (100, HUNDREDS)
        head, tail = divmod(number, divisor)
        return names[head] + (' e ' + number_words(tail) if tail else '')
    head, tail = divmod(number, 1000)
    prefix = ('mil' if head == 1 else SMALL[head] + ' mil')
    joiner = ' e ' if tail < 100 or tail % 100 == 0 else ' '
    return prefix + (joiner + number_words(tail) if tail else '')


DAY_WORDS = {number_words(n): n for n in range(1, 32)}
DAY_WORDS.update({'primeiro': 1, 'catorze': 14})
YEAR_WORDS = {number_words(n): n for n in range(1000, 3000)}


def plain(value):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', value.lower())
                           if not unicodedata.combining(c)).split())


def normalize_date(value):
    value = plain(value)
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return date.fromisoformat(value).isoformat()
    numeric = re.fullmatch(r'(\d{1,2})/(\d{1,2})/(\d{4})', value)
    if numeric:
        day, month, year = map(int, numeric.groups())
        return date(year, month, day).isoformat()
    parts = re.split(r'\s+de\s+', value)
    if len(parts) != 3 or parts[1] not in MONTHS:
        raise ValueError('Data incompleta ou desconhecida.')
    day_text, month, year_text = parts
    day_text = re.sub(r'(?<=\d)[oº°]$', '', day_text)
    day = int(day_text) if re.fullmatch(r'\d{1,2}', day_text) else DAY_WORDS.get(day_text)
    year = int(year_text) if re.fullmatch(r'\d{4}', year_text) else YEAR_WORDS.get(year_text)
    if day is None or year is None:
        raise ValueError('Dia ou ano incompleto ou desconhecido.')
    return date(year, MONTHS[month], day).isoformat()


def recover_cover_dates(fields, evidence, alerts, text, identification):
    """Recupera somente campos rotulados da capa, sem usar datas de anexos."""
    labels = {'assinatura': 'assinatura', 'data da assinatura': 'assinatura',
              'data de assinatura': 'assinatura', 'pagamento': 'pagamento',
              'data de pagamento': 'pagamento', 'data do pagamento': 'pagamento',
              'inicio da vigencia': 'vigencia_inicio', 'fim da vigencia': 'vigencia_fim',
              'termino da vigencia': 'vigencia_fim', 'vigencia': 'intervalo'}
    pattern = re.compile(r'^(' + '|'.join(sorted(labels, key=len, reverse=True)) + r')\s*:?\s*(.*)$')
    candidates = {}
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, raw in enumerate(lines):
        match = pattern.fullmatch(plain(raw))
        if not match:
            continue
        value, quote = match[2], raw
        if not value and index + 1 < len(lines):
            value = plain(lines[index + 1])
            quote += '\n' + lines[index + 1]
        field = labels[match[1]]
        if field == 'intervalo':
            parts = re.split(r'\s+(?:a|ate)\s+', value)
            if len(parts) != 2:
                continue  # Não calcular vigência a partir de um prazo em meses.
            entries = zip(('vigencia_inicio', 'vigencia_fim'), parts)
        else:
            entries = [(field, value)]
        for key, written in entries:
            try:
                parsed = normalize_date(written)
            except ValueError:
                continue
            candidates.setdefault(key, []).append((parsed, quote))
    recovered = {}
    for field, options in candidates.items():
        values = {item[0] for item in options}
        if len(values) != 1 or (fields.get(field) and fields[field] not in values):
            alerts.append(f'Datas divergentes para {field} na capa; confira o original.')
            continue
        value, quote = options[0]
        recovered[field] = (value, quote)
        if not fields.get(field):
            fields[field] = value
            evidence[:] = [item for item in evidence if item['campo'] != field]
            evidence.append({'campo': field, 'pagina': 1, 'trecho': quote})
            alerts.append(f'Data de {field} recuperada do campo explícito da capa.')
    # A identidade do processo não apaga a data do instrumento da capa.
    primary = {'processo_do_aditivo': ('assinatura', 'Assinatura'),
               'processo_de_pagamento': ('pagamento', 'Pagamento')}.get(identification.get('regra'))
    if primary and not identification.get('ambiguo') and not fields.get('data_documento'):
        key, kind = primary
        if key in recovered and (not fields.get('tipo_data') or plain(fields['tipo_data']) == plain(kind)):
            value, quote = recovered[key]
            fields.update(data_documento=value, tipo_data=kind)
            evidence[:] = [item for item in evidence if item['campo'] not in {'data_documento', 'tipo_data'}]
            evidence.extend({'campo': key, 'pagina': 1, 'trecho': quote}
                            for key in ('data_documento', 'tipo_data'))


def recover_dateline(fields, evidence, alerts, pages):
    """Usa local/data como alternativa, registrando a página e a origem."""
    if fields.get('data_documento'):
        return
    candidates = []
    for page, text in enumerate(pages, 1):
        for line in text.splitlines():
            match = re.fullmatch(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s.'’/–—-]+,\s*(.+?)\.?\s*", line.strip())
            if not match:
                continue
            try:
                value = normalize_date(match[1])
            except ValueError:
                continue
            is_dfd = 'documento de formalizacao de demanda' in plain(text)
            kind = 'Emissão do DFD (documento de apoio)' if is_dfd else f'Data indicada no documento da página {page}'
            candidates.append((value, page, line.strip(), kind))
    if not candidates:
        return
    # A capa tem prioridade; não escolher arbitrariamente entre datas distintas.
    candidates = [c for c in candidates if c[1] == min(item[1] for item in candidates)]
    if len({c[0] for c in candidates}) != 1:
        alerts.append('Há datas distintas de local/data; confira a data principal.')
        return
    value, page, quote, kind = candidates[0]
    fields.update(data_documento=value, tipo_data=kind)
    evidence[:] = [e for e in evidence if e['campo'] not in {'data_documento', 'tipo_data'}]
    evidence.extend({'campo': key, 'pagina': page, 'trecho': quote} for key in ('data_documento', 'tipo_data'))
    alerts.append(f'Data principal obtida de local/data na página {page}: {kind}.')
