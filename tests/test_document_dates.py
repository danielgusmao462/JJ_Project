import unittest
from unittest.mock import patch

import httpx

from extraction_refinements.document_dates import DATE_FIELDS, normalize_date, recover_cover_dates
from extract import extract_pdf, validate_fields
from test_core import model_response, pdf_bytes, valid_fields


class DocumentDateTests(unittest.TestCase):
    def test_written_dates_and_all_months(self):
        for month, name in enumerate('janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro'.split(), 1):
            with self.subTest(month=name):
                self.assertEqual(normalize_date(f'  15  de {name.upper()} de 2025 '), f'2025-{month:02d}-15')
        for written, expected in [('30 de maio de 2025', '2025-05-30'),
                                  ('trinta de maio de dois mil e vinte e cinco', '2025-05-30'),
                                  ('primeiro de março de dois mil e vinte e quatro', '2024-03-01'),
                                  ('1º de março de 2024', '2024-03-01'),
                                  ('vinte e nove de fevereiro de 2024', '2024-02-29'),
                                  ('31/12/2025', '2025-12-31')]:
            self.assertEqual(normalize_date(written), expected)

    def test_all_fields_are_normalized(self):
        result = validate_fields(dict.fromkeys(DATE_FIELDS, '30 de maio de 2025'))
        for key in DATE_FIELDS:
            self.assertEqual(result[key], '2025-05-30')
        self.assertEqual(validate_fields({'assinatura': '2025-05-30'})['assinatura'], '2025-05-30')

    def test_invalid_incomplete_or_relative_dates_are_rejected(self):
        for value in ['31 de abril de 2025', '29 de fevereiro de 2025', 'maio de 2025',
                      '30 de maio', '30 de maio de 25', '12 meses', '2025-2-1',
                      '30 de desconhecido de 2025', '2025-02-30', 'ontem']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_date(value)

    def recover(self, text, fields=None, rule='processo_do_aditivo'):
        fields = dict.fromkeys(['assinatura', 'pagamento', 'vigencia_inicio', 'vigencia_fim', 'data_documento', 'tipo_data']) if fields is None else fields
        evidence, alerts = [], []
        recover_cover_dates(fields, evidence, alerts, text, {'regra': rule, 'ambiguo': False})
        return fields, evidence, alerts

    def test_label_on_previous_line_and_primary_amendment_date(self):
        fields, evidence, _ = self.recover('ASSINATURA:\n\n30 de maio de 2025\nCONTRATADA: Empresa')
        self.assertEqual(fields['assinatura'], '2025-05-30')
        self.assertEqual(fields['data_documento'], '2025-05-30')
        self.assertEqual(fields['tipo_data'], 'Assinatura')
        self.assertTrue(all(e['pagina'] == 1 and '30 de maio de 2025' in e['trecho'] for e in evidence))

    def test_validity_dates_remain_separate_from_payment(self):
        fields, _, _ = self.recover('VIGÊNCIA: 1º de junho de 2025 a 31 de maio de 2026\nDATA DO PAGAMENTO: 15 de junho de 2025', rule='processo_de_pagamento')
        self.assertEqual(fields['vigencia_inicio'], '2025-06-01')
        self.assertEqual(fields['vigencia_fim'], '2026-05-31')
        self.assertEqual(fields['data_documento'], '2025-06-15')
        self.assertEqual(fields['tipo_data'], 'Pagamento')

    def test_conflicts_preserve_extracted_values_and_warn(self):
        fields, _, alerts = self.recover('ASSINATURA: 30 de maio de 2025', {'assinatura': '2025-05-20'})
        self.assertEqual(fields['assinatura'], '2025-05-20')
        self.assertNotIn('data_documento', fields)
        self.assertTrue(alerts)
        fields, _, alerts = self.recover('ASSINATURA: 30 de maio de 2025\nASSINATURA: 31 de maio de 2025')
        self.assertIsNone(fields['assinatura'])
        self.assertIsNone(fields['data_documento'])
        self.assertTrue(alerts)

    def test_does_not_promote_incidental_date_or_calculate_deadline(self):
        fields, evidence, _ = self.recover('Ofício de 27 de maio de 2025\nVIGÊNCIA: 12 meses\nLei de 21 de junho de 1993')
        self.assertTrue(all(value is None for value in fields.values()))
        self.assertEqual(evidence, [])
        fields, _, _ = self.recover('ASSINATURA: 30 de maio de 2025', rule='processo_de_dispensa')
        self.assertEqual(fields['assinatura'], '2025-05-30')
        self.assertIsNone(fields['data_documento'])

    @patch('pypdf._page.PageObject.extract_text')
    @patch('httpx.HTTPTransport.handle_request')
    def test_pipeline_recovers_omitted_date_without_losing_process_identity(self, transport, text):
        text.return_value = '2º TERMO ADITIVO AO CONTRATO 151/2023\nPROCESSO ADMINISTRATIVO Nº 079/2023\nASSINATURA: 30 de maio de 2025'
        transport.return_value = httpx.Response(200, json=model_response(dict(valid_fields(), data_documento=None, tipo_data=None)))
        result = extract_pdf(pdf_bytes(), 'fake', 'model')
        self.assertEqual(result['campos']['numero'], '079/2023')
        self.assertEqual(result['campos']['tipo'], 'Processo Administrativo')
        self.assertEqual(result['campos']['assinatura'], '2025-05-30')
        self.assertEqual(result['campos']['data_documento'], '2025-05-30')

    @patch('httpx.HTTPTransport.handle_request')
    def test_pipeline_accepts_written_model_date_without_text_layer(self, transport):
        transport.return_value = httpx.Response(200, json=model_response(dict(valid_fields(), data_documento='trinta de maio de dois mil e vinte e cinco')))
        result = extract_pdf(pdf_bytes(), 'fake', 'model')
        self.assertEqual(result['campos']['data_documento'], '2025-05-30')

    @patch('pypdf._page.PageObject.extract_text')
    @patch('httpx.HTTPTransport.handle_request')
    def test_dispensa_uses_dfd_dateline_on_second_page(self, transport, text):
        text.side_effect = ['DISPENSA ELETRÔNICA Nº 017/2025\nCONTRATO Nº 169/2025',
                            'Monte Santo-Bahia, 07 de abril de 2025.\nDOCUMENTO DE FORMALIZAÇÃO DE DEMANDA (DFD)']
        transport.return_value = httpx.Response(200, json=model_response(dict(valid_fields(), data_documento=None, tipo_data=None)))
        result = extract_pdf(pdf_bytes(2), 'fake', 'model')
        self.assertEqual(result['campos']['data_documento'], '2025-04-07')
        self.assertEqual(result['campos']['tipo_data'], 'Emissão do DFD (documento de apoio)')
        self.assertEqual(result['campos']['numero'], '017/2025')
        self.assertIsNone(result['campos']['assinatura'])
        evidence = next(e for e in result['evidencias'] if e['campo'] == 'data_documento')
        self.assertEqual(evidence['pagina'], 2)
        self.assertEqual(evidence['trecho'], 'Monte Santo-Bahia, 07 de abril de 2025.')

    def test_dateline_respects_existing_date_and_conflicts(self):
        from extraction_refinements.document_dates import recover_dateline
        fields = {'data_documento': '2025-05-30', 'tipo_data': 'Assinatura'}
        recover_dateline(fields, [], [], ['Salvador, 7 de abril de 2025.'])
        self.assertEqual(fields['data_documento'], '2025-05-30')
        fields, alerts = {}, []
        recover_dateline(fields, [], alerts, ['Salvador, 7 de abril de 2025.\nSalvador, 8 de abril de 2025.'])
        self.assertNotIn('data_documento', fields)
        self.assertTrue(alerts)
