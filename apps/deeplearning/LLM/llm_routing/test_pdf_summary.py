import base64
import copy
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import attachment_inputs as attachments
import pdf_summary
import server_routing as routing


def pdf_file(pages, name='report.pdf'):
    return {'name': name, 'content_base64': base64.b64encode(f'%PDF-1.4\n{pages}'.encode()).decode()}


class PDFSummaryTests(unittest.TestCase):
    def setUp(self):
        self.scanned = set()
        self.page_size = 0
        self.commands = []
        self.addCleanup(patch.stopall)
        patch.object(attachments.shutil, 'which', side_effect=lambda command: command).start()
        patch.object(attachments.subprocess, 'run', side_effect=self.poppler).start()

    def poppler(self, command, **kwargs):
        self.commands.append(command)
        if command[0] == 'pdfinfo':
            pages = int(Path(command[-1]).read_bytes().splitlines()[1])
            return subprocess.CompletedProcess(command, 0, stdout=f'Pages: {pages}\n'.encode())
        first, last = int(command[command.index('-f') + 1]), int(command[command.index('-l') + 1])
        if command[0] == 'pdftotext':
            text = ''.join(('' if page in self.scanned else f'PAGE-{page} ' + 'x' * self.page_size) + '\f'
                           for page in range(first, last + 1))
            Path(command[-1]).write_text(text)
        else:
            for page in range(first, last + 1):
                Path(f'{command[-1]}-{page:03d}.png').write_bytes(f'image-page-{page}'.encode())
        return subprocess.CompletedProcess(command, 0)

    def payload(self, pages=45, **extras):
        return {'prompt': '전체 내용을 요약해 주세요', 'files': [pdf_file(pages)],
                'user_id': 'telegram:1:42:42:0', 'client_id': 'telegram:1:42:42:0',
                'target_id': 'chosen', 'model': 'vision', 'timeout': 180, **extras}

    def summarize(self, payload, generate=None):
        generate = generate or Mock(side_effect=lambda body: {'response': '결과 ' + str(len(self.commands)), 'llm_dispatch_count': 1})
        return pdf_summary.summarize_pdf(payload, pdf_summary.plan_pdf_summary(payload), generate), generate

    def test_output_tokens_sum_chunks_and_final_and_preserve_unknown(self):
        generate = Mock(return_value={'response':'summary','raw':{'usage':{'completion_tokens':10}}})
        result, _ = self.summarize(self.payload(21), generate)
        self.assertEqual(result['pdf_output_tokens'],30)
        generate = Mock(side_effect=[{'response':'first','raw':{'eval_count':10}},
                                     {'response':'second'}, {'response':'final','raw':{'eval_count':5}}])
        result, _ = self.summarize(self.payload(21),generate)
        self.assertIsNone(result['pdf_output_tokens'])

    def test_45_pages_are_processed_once_and_combined_with_original_request(self):
        payload = self.payload()
        original = copy.deepcopy(payload)
        result, generate = self.summarize(payload)
        self.assertEqual([(r['page_start'], r['page_end']) for r in result['pdf_summary']['ranges']],
                         [(1, 20), (21, 40), (41, 45)])
        self.assertEqual(result['pdf_summary']['pages'], 45)
        self.assertTrue(result['pdf_summary']['complete'])
        self.assertEqual(result['llm_dispatch_count'], 4)
        self.assertEqual(generate.call_count, 4)
        page_content = '\n'.join(call.args[0]['prompt'] for call in generate.call_args_list[:-1])
        self.assertEqual(set(map(int, re.findall(r'PAGE-(\d+)\b', page_content))), set(range(1, 46)))
        for call in generate.call_args_list:
            body = call.args[0]
            for key in ('user_id', 'client_id', 'target_id', 'model'):
                self.assertEqual(body[key], payload[key])
            self.assertIn(original['prompt'], body['prompt'])
            self.assertNotIn('files', body)
        final = generate.call_args.args[0]['prompt']
        for first, last in ((1, 20), (21, 40), (41, 45)):
            self.assertIn(f'{first}–{last}페이지', final)
        self.assertNotIn('PAGE-1', final)  # Final input contains intermediate notes, not raw pages.
        self.assertEqual(payload, original)

    def test_final_retries_report_progress_and_preserve_long_timeout(self):
        notices = []
        generate = Mock(side_effect=[{'response': 'first'}, {'response': 'second'},
                                    TimeoutError('timeout one'), TimeoutError('timeout two'),
                                    {'response': 'final success'}])
        payload = self.payload(21)
        result = pdf_summary.summarize_pdf(payload, pdf_summary.plan_pdf_summary(payload), generate, progress=notices.append)
        self.assertTrue(result['pdf_summary']['complete'])
        self.assertEqual(result['pdf_summary']['final_attempts'], 3)
        self.assertIn('final success', result['response'])
        self.assertTrue(any('timeout one' in text for text in notices))
        self.assertTrue(any('21/21' in text for text in notices))
        for call in generate.call_args_list[-3:]:
            self.assertTrue(call.args[0].pdf_final)
            self.assertEqual(call.args[0]['timeout'], 600)
            self.assertGreaterEqual(call.args[0]['request_timeout'], 660)

    def test_final_backend_timeout_avoids_repeated_model_shortening(self):
        body = pdf_summary.RoutingRequest({'prompt': '최종 통합', 'timeout': 600})
        body.pdf_final = True
        target = routing.LLMTarget(id='cloud', name='Cloud', host='localhost', port=1, api_type='bedrock')
        with patch.object(routing, 'reserve_model_dispatch', return_value=(100, 2)), \
                patch.object(routing, 'BedrockClient') as client, \
                patch.object(routing, 'record_access'), patch.object(routing, 'update_client_stats'):
            client.return_value.converse.return_value = {'response': '최종 결과'}
            routing.execute_prompt(target, body, 'test')
            self.assertEqual(client.return_value.converse.call_args.args[1], 600)

    def test_final_exhaustion_returns_all_completed_notes_as_partial(self):
        generate = Mock(side_effect=[{'response': 'first notes'}, {'response': 'last notes'},
                                    TimeoutError('down'), TimeoutError('down'), TimeoutError('down')])
        result, _ = self.summarize(self.payload(21), generate)
        self.assertFalse(result['pdf_summary']['complete'])
        self.assertIn('first notes', result['response'])
        self.assertIn('last notes', result['response'])
        self.assertIn('down', result['response'])

    def test_detailed_nested_failure_and_secret_redaction(self):
        try:
            try:
                raise TimeoutError('backend timeout password=private-value')
            except Exception as exc:
                raise RuntimeError('all failed') from exc
        except Exception as exc:
            detail = pdf_summary.error_detail(exc)
        self.assertIn('TimeoutError', detail)
        self.assertNotIn('private-value', detail)

    def test_document_extraction_preserves_every_range_without_lossy_summary(self):
        payload = pdf_summary.RoutingRequest(self.payload(21))
        payload.document_task = 'extract'
        generate = Mock(side_effect=[{'response': 'amount: 123'}, {'response': 'amount: 456'}])
        result, _ = self.summarize(payload, generate)
        self.assertEqual(generate.call_count, 2)
        self.assertIn('amount: 123', result['response'])
        self.assertIn('amount: 456', result['response'])
        self.assertIn('정보 추출', result['response'])
        self.assertTrue(result['pdf_summary']['complete'])

    def test_boundaries_20_21_40_41(self):
        for count, expected in ((20, None), (21, [(1, 20), (21, 21)]),
                                (40, [(1, 20), (21, 40)]), (41, [(1, 20), (21, 40), (41, 41)])):
            with self.subTest(count=count):
                payload = self.payload(count)
                plan = pdf_summary.plan_pdf_summary(payload)
                if expected is None:
                    self.assertIsNone(plan)
                else:
                    result, _ = self.summarize(payload)
                    self.assertEqual([(r['page_start'], r['page_end']) for r in result['pdf_summary']['ranges']], expected)

    def test_ocr_and_scanned_pages_reach_models_without_repeat_conversion(self):
        for ocr in (True, False):
            with self.subTest(ocr=ocr):
                self.commands.clear()
                self.scanned = set(range(1, 22))
                images = []
                def generate(body):
                    before = len(self.commands)
                    normalized = attachments.prepare_attachments(body)
                    self.assertEqual(len(self.commands), before)
                    if normalized.get('images'):
                        images.extend(base64.b64decode(image.split(',', 1)[1]).decode() for image in normalized['images'])
                        self.assertIn(attachments.DOCUMENT_SYSTEM_PROMPT, normalized['system'])
                        self.assertEqual(attachments.OCR_SYSTEM_PROMPT in normalized['system'], ocr)
                    return {'response': '구간 요약'}
                result, _ = self.summarize(self.payload(21, ocr_reply=ocr), generate)
                self.assertEqual(images, [f'image-page-{page}' for page in range(1, 22)])
                self.assertEqual(result['pdf_summary']['pages'], 21)

    def test_mixed_text_and_scan_pages_are_not_omitted(self):
        self.scanned = {2, 21, 41}
        result, generate = self.summarize(self.payload())
        images = [base64.b64decode(image.split(',', 1)[1]).decode()
                  for call in generate.call_args_list for image in call.args[0].get('images', [])]
        self.assertEqual(images, ['image-page-2', 'image-page-21', 'image-page-41'])
        self.assertEqual(result['pdf_summary']['pages'], 45)

    def test_all_pdfs_and_other_attachments_are_included(self):
        payload = self.payload(21)
        payload['files'].append(pdf_file(5, 'appendix.pdf'))
        payload['files'].append({'name': 'notes.txt', 'content_base64': base64.b64encode(b'additional reference').decode()})
        result, generate = self.summarize(payload)
        self.assertEqual(result['pdf_summary']['pages'], 26)
        self.assertEqual(result['pdf_summary']['parts'], 3)
        for call in generate.call_args_list[:-1]:
            self.assertIn('additional reference', call.args[0]['prompt'])
        self.assertIn('appendix.pdf', generate.call_args.args[0]['prompt'])

    def test_dense_ranges_are_divided_further_without_dropping_pages(self):
        self.page_size = 8000
        result, _ = self.summarize(self.payload(21))
        self.assertEqual([(r['page_start'], r['page_end']) for r in result['pdf_summary']['ranges']],
                         [(1, 10), (11, 20), (21, 21)])
        self.assertEqual(result['pdf_summary']['pages'], 21)

    def test_single_oversized_page_reports_incomplete_summary(self):
        self.page_size = attachments.MAX_TEXT_BYTES + 1
        generate = Mock()
        with self.assertRaisesRegex(ValueError, '1–1페이지.*전체 요약'):
            self.summarize(self.payload(21), generate)
        generate.assert_not_called()

    def test_stage_failure_or_empty_result_never_becomes_complete_summary(self):
        for failure in (RuntimeError('backend down'), {'response': ''}, {'ok': False, 'error': 'backend down'}):
            generate = Mock(side_effect=[{'response': 'first range'}, failure])
            with self.assertRaisesRegex(RuntimeError, '21–40페이지.*전체 PDF 요약이 완료되지 않았습니다'):
                self.summarize(self.payload(), generate)
            self.assertEqual(generate.call_count, 2)

    def test_large_intermediate_notes_are_reduced_before_final_summary(self):
        def generate(body):
            text = body['prompt']
            if '현재 PDF 구간:' in text:
                return {'response': '중간 내용' * 2500}
            if '2000자 이내로 압축' in text:
                return {'response': '보존된 중간 요약'}
            self.assertLess(len(text), pdf_summary.FINAL_INPUT_CHARS + 1000)
            return {'response': '문서 전체 최종 결과'}
        result, _ = self.summarize(self.payload(), generate)
        self.assertIn('문서 전체 최종 결과', result['response'])
        self.assertGreater(result['llm_dispatch_count'], 4)

    def test_nonshrinking_intermediate_output_fails_instead_of_truncating(self):
        generate = Mock(return_value={'response': 'x' * 20_000})
        with self.assertRaisesRegex(RuntimeError, '압축하지 못해'):
            self.summarize(self.payload(21), generate)

    def test_history_and_system_settings_are_preserved(self):
        payload = self.payload(21, system='사용자 지정 지침', messages=[
            {'role': 'user', 'content': '이전 질문'}, {'role': 'assistant', 'content': '이전 응답'},
            {'role': 'user', 'content': '현재 요청'}])
        payload.pop('prompt')
        _, generate = self.summarize(payload)
        for call in generate.call_args_list:
            body = call.args[0]
            self.assertEqual(body['messages'][:2], payload['messages'][:2])
            self.assertIn('현재 요청', body['messages'][-1]['content'])
            self.assertIn('사용자 지정 지침', body['system'])

    def test_invalid_ranges_and_missing_or_corrupt_tools_fail_before_llm(self):
        for first, last in ((0, 20), (21, 20), (1, 21), (1, 99), (True, 2), ('1', 2), (None, 2)):
            with self.subTest(first=first, last=last):
                payload = self.payload(21)
                payload['files'][0].update(page_start=first, page_end=last)
                with self.assertRaises(ValueError):
                    attachments.prepare_attachments(payload)
        with patch.object(attachments.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(ValueError, 'Poppler'):
                pdf_summary.plan_pdf_summary(self.payload())
        with patch.object(attachments.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'pdfinfo')):
            with self.assertRaisesRegex(ValueError, '암호화 또는 손상'):
                pdf_summary.plan_pdf_summary(self.payload())

    def test_route_prompt_uses_normal_routing_for_every_stage(self):
        target = routing.LLMTarget(id='chosen', name='Chosen', host='localhost', port=1, model='vision')
        dispatched = []
        def dispatch(handler, payload, selected):
            dispatched.append(payload)
            self.assertIs(selected, target)
            self.assertNotIn('files', payload)
            return {'response': f'요약 {len(dispatched)}', 'target_id': target.id,
                    'target_host': 'localhost', 'target_port': 1, 'llm_dispatch_count': 2}
        handler = SimpleNamespace(headers={}, client_address=('telegram', 0))
        with patch.object(routing, 'handle_memory_command', return_value=None), \
                patch.object(routing, 'with_memory_context', side_effect=lambda p, _: p), \
                patch.object(routing, 'dispatch_prompt_to_target', side_effect=dispatch):
            result = routing.route_prompt(handler, self.payload(21), selected_target=target)
        self.assertEqual(len(dispatched), 3)
        self.assertEqual(result['llm_dispatch_count'], 6)
        self.assertEqual(result['prompt_forward_count'], 6)
        self.assertEqual(result['pdf_summary']['pages'], 21)
        self.assertEqual(result['target_host'], 'localhost')


def make_pdf(pages):
    """Small original PDF fixture, with one numbered text stream on every page."""
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    kids = []
    for page in range(1, pages + 1):
        page_id = len(objects) + 1
        kids.append(f'{page_id} 0 R')
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] /Resources << /Font << /F1 3 0 R >> >> /Contents {page_id + 1} 0 R >>'.encode())
        content = f'BT /F1 8 Tf 4 36 Td (Page {page}) Tj ET'.encode()
        objects.append(f'<< /Length {len(content)} >>\nstream\n'.encode() + content + b'\nendstream')
    objects[1] = f'<< /Type /Pages /Count {pages} /Kids [ {" ".join(kids)} ] >>'.encode()
    output, offsets = bytearray(b'%PDF-1.4\n'), [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f'{number} 0 obj\n'.encode() + obj + b'\nendobj\n')
    start = len(output)
    output.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:
        output.extend(f'{offset:010d} 00000 n \n'.encode())
    output.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode())
    return bytes(output)


class RealPopplerPDFTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('pdfinfo') and shutil.which('pdftoppm'), 'Poppler is not installed')
    def test_real_21_page_pdf_is_rendered_in_two_ranges_and_combined(self):
        payload = {'prompt': '전체 내용 요약', 'ocr_reply': True,
                   'files': [{'name': '21-pages.pdf', 'content_base64': base64.b64encode(make_pdf(21)).decode()}]}
        seen = []
        def generate(body):
            seen.append(len(body.get('images', [])))
            return {'response': '실제 PDF 변환 후 테스트 요약'}
        result = pdf_summary.summarize_pdf(payload, pdf_summary.plan_pdf_summary(payload), generate)
        self.assertEqual(seen, [20, 1, 0])
        self.assertEqual(result['pdf_summary']['pages'], 21)
        self.assertIn('21페이지', result['response'])


if __name__ == '__main__':
    unittest.main()
