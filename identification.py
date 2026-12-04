"""Identificação conservadora da capa, independente de município e numeração.

Só títulos/identificadores em linhas próprias são candidatos. Menções no corpo
ou em anexos não determinam a identidade do cadastro. Texto ilegível fica para
análise visual da IA e revisão humana, sem tentar adivinhar números.
"""
import re
import unicodedata


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text)
                   if not unicodedata.combining(c)).upper()


LABELS = {
    'pagamento': r'PROCESSO\s+DE\s+PAGAMENTO',
    'administrativo': r'PROCESSO\s+ADMINISTRATIVO',
    'dispensa': r'DISPENSA(?:\s+DE\s+LICITACAO|\s+ELETRONICA)?',
    'pregao': r'PREGAO(?:\s+ELETRONICO|\s+PRESENCIAL)?',
    'contrato': r'CONTRATO',
}
NUMBER = r'\s*(?:N(?:[Oº°®0]|UMERO)?[.:\s]*)?\s*(\d+(?:\s*[/\-]\s*\d{4})?)\s*$'
TYPES = {'pagamento': 'Processo de Pagamento', 'administrativo': 'Processo Administrativo',
         'dispensa': 'Dispensa de Licitação', 'pregao': 'Pregão', 'contrato': 'Contrato'}


def identify_cover(text):
    candidates = []
    amendment = False
    # Limita aos títulos antes dos campos descritivos da capa. Não lê anexos.
    for raw in text.splitlines():
        line = normalize(raw.strip())
        if re.match(r'^(?:FUNDAMENTACAO|OBJETO|MOTIVACAO|CONTRATADA|CONTRATANTE|CLAUSULA)\b', line):
            break
        if re.match(r'^\d+\s*[Oº°]?\s*TERMO\s+ADITIVO\b', line):
            amendment = True
            candidates.append({'categoria': 'aditivo', 'tipo': 'Termo Aditivo',
                               'numero': None, 'pagina': 1, 'trecho': raw.strip()})
            # O número depois de CONTRATO é uma referência, nunca do aditivo.
            contract = re.search(r'CONTRATO' + NUMBER, line)
            if contract:
                candidates.append({'categoria': 'contrato', 'tipo': 'Contrato',
                                   'numero': re.sub(r'\s+', '', contract[1]),
                                   'pagina': 1, 'trecho': raw.strip()})
            continue
        for category, label in LABELS.items():
            match = re.fullmatch(label + NUMBER, line)
            if match:
                kind = TYPES[category]
                if category == 'dispensa' and 'ELETRONICA' in line:
                    kind = 'Dispensa Eletrônica'
                candidates.append({'categoria': category, 'tipo': kind,
                                   'numero': re.sub(r'\s+', '', match[1]),
                                   'pagina': 1, 'trecho': raw.strip()})
                break
    categories = {c['categoria'] for c in candidates}
    selected = None
    rule = None
    if 'pagamento' in categories:
        category, rule = 'pagamento', 'processo_de_pagamento'
    elif amendment:
        category, rule = 'administrativo', 'processo_do_aditivo'
    elif 'dispensa' in categories:
        category, rule = 'dispensa', 'processo_de_dispensa'
    elif 'administrativo' in categories:
        category, rule = 'administrativo', 'processo_administrativo_da_capa'
    else:
        category = None
    choices = [c for c in candidates if c['categoria'] == category]
    if len({c['numero'] for c in choices}) == 1:
        selected = choices[0]
    return {'candidatos': candidates, 'principal': selected, 'regra': rule,
            'ambiguo': bool(category and selected is None)}


def reconcile_identity(fields, evidence, alerts, text):
    identification = identify_cover(text)
    principal = identification['principal']
    if identification['ambiguo']:
        # Não aceitar uma escolha arbitrária da IA quando a capa contradiz a
        # regra ou fornece mais de um número para o processo principal.
        fields['tipo'] = fields['numero'] = None
        evidence[:] = [e for e in evidence if e['campo'] not in {'tipo', 'numero'}]
        alerts.append('Identificação principal ambígua na capa: confira o processo e seu número. Contrato e aditivo não substituem o processo.')
    elif principal:
        changed = fields['tipo'] != principal['tipo'] or fields['numero'] != principal['numero']
        fields['tipo'], fields['numero'] = principal['tipo'], principal['numero']
        evidence[:] = [e for e in evidence if e['campo'] not in {'tipo', 'numero'}]
        evidence.extend({'campo': key, 'pagina': 1, 'trecho': principal['trecho']}
                        for key in ('tipo', 'numero'))
        if changed:
            alerts.append('Tipo e número ajustados pela identificação do processo na capa; confira as evidências.')
    return identification
