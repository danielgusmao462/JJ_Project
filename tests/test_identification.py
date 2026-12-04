import unittest
from unittest.mock import patch

import httpx

from extract import extract_pdf
from extraction_refinements.identification import identify_cover, reconcile_identity
from test_core import model_response, pdf_bytes, valid_fields


class CoverIdentificationTests(unittest.TestCase):
    def test_amendments_use_administrative_process_with_varied_numbers(self):
        for ordinal, contract, process, tender in [(2, '151/2023', '079/2023', '026/2023'),
                                                   (5, '009/2024', '820/2024', '110/2024')]:
            for marker in ('N°', 'Nº', 'N.', 'NÚMERO', ''):
                with self.subTest(ordinal=ordinal, marker=marker):
                    text = (f'{ordinal}º TERMO ADITIVO AO CONTRATO {contract}\n'
                            f'PROCESSO ADMINISTRATIVO {marker} {process}\n'
                            f'PREGÃO ELETRÔNICO Nº {tender}\nOBJETO: serviços')
                    result = identify_cover(text)
                    self.assertEqual(result['principal']['tipo'], 'Processo Administrativo')
                    self.assertEqual(result['principal']['numero'], process)
                    self.assertEqual(len(result['candidatos']), 4)

    def test_dispensa_priority_and_preservation_of_leading_zeroes(self):
        for kind in ('DISPENSA ELETRÔNICA', 'DISPENSA DE LICITAÇÃO', 'DISPENSA'):
            result = identify_cover(f'PROCESSO ADMINISTRATIVO Nº 900/2027\n{kind} Nº 003/2027\nCONTRATO Nº 810/2027')
            self.assertEqual(result['principal']['numero'], '003/2027')
            self.assertEqual(result['regra'], 'processo_de_dispensa')

    def test_origin_dispensa_does_not_replace_process_of_amendment(self):
        result = identify_cover('3º TERMO ADITIVO AO CONTRATO 120/2024\nPROCESSO ADMINISTRATIVO Nº 032/2024\nDISPENSA Nº 008/2024')
        self.assertEqual(result['principal']['numero'], '032/2024')

    def test_payment_process_is_not_commitment_number(self):
        result = identify_cover('PROCESSO DE PAGAMENTO N0 1200\nEmpenho Nº 300/2026')
        self.assertEqual(result['principal']['numero'], '1200')
        self.assertEqual(result['principal']['tipo'], 'Processo de Pagamento')

    def test_body_references_do_not_override_isolated_contract(self):
        fields = dict(valid_fields(), numero='400/2026')
        result = reconcile_identity(fields, [], [], 'CONTRATO Nº 400/2026\nOBJETO: serviço\nPROCESSO ADMINISTRATIVO Nº 020/2026')
        self.assertIsNone(result['principal'])
        self.assertEqual(fields['tipo'], 'Contrato')
        self.assertEqual(fields['numero'], '400/2026')

    def test_missing_or_conflicting_process_requires_review(self):
        for ending in ('', '\nPROCESSO ADMINISTRATIVO Nº 001/2026\nPROCESSO ADMINISTRATIVO Nº 002/2026'):
            fields = dict(valid_fields(), numero='010/2026')
            evidence = [{'campo': 'numero', 'pagina': 1, 'trecho': 'CONTRATO 010/2026'}]
            alerts = []
            result = reconcile_identity(fields, evidence, alerts, '1º TERMO ADITIVO AO CONTRATO 010/2026' + ending)
            self.assertTrue(result['ambiguo'])
            self.assertIsNone(fields['tipo'])
            self.assertIsNone(fields['numero'])
            self.assertEqual(evidence, [])
            self.assertTrue(alerts)

    def test_unknown_or_unreadable_cover_does_not_invent_identifiers(self):
        for text in ('', 'PROCESSO ADMINISTRATIVO Nº O?9/2023', 'Uma referência ao PROCESSO ADMINISTRATIVO Nº 079/2023'):
            self.assertIsNone(identify_cover(text)['principal'])

    @patch('pypdf._page.PageObject.extract_text')
    @patch('httpx.HTTPTransport.handle_request')
    def test_pipeline_corrects_wrong_model_identity_and_replaces_evidence(self, transport, text):
        text.return_value = '2º TERMO ADITIVO AO CONTRATO 151/2023\nPROCESSO ADMINISTRATIVO Nº 079/2023\nPREGÃO ELETRÔNICO Nº 026/2023'
        transport.return_value = httpx.Response(200, json=model_response(dict(valid_fields(), tipo='2º TERMO ADITIVO AO CONTRATO', numero='151/2023')))
        result = extract_pdf(pdf_bytes(), 'fake', 'test-model')
        self.assertEqual(result['campos']['tipo'], 'Processo Administrativo')
        self.assertEqual(result['campos']['numero'], '079/2023')
        evidence = [e for e in result['evidencias'] if e['campo'] in {'tipo', 'numero'}]
        self.assertEqual(len(evidence), 2)
        self.assertTrue(all('079/2023' in e['trecho'] and e['pagina'] == 1 for e in evidence))
        self.assertEqual(result['identificacao']['regra'], 'processo_do_aditivo')
