import subprocess
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PyPDF2 import PdfWriter
from app import jobs, latex_build, main, pdf_processing
from app.models import Block, JobStatus


class AppTests(unittest.TestCase):
    def setUp(self):
        self.test_root = Path(__file__).resolve().parents[1] / 'data' / 'tests'
        self.root = self.test_root / str(uuid4())
        self.root.mkdir(parents=True)
        self.addCleanup(self.clean_files)
        for module in (jobs, main, latex_build):
            p = patch.object(module, 'JOBS_DIR', self.root)
            p.start()
            self.addCleanup(p.stop)
        jobs._jobs.clear()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def clean_files(self):
        if self.root.resolve().parent != self.test_root.resolve():
            raise RuntimeError('Refusing to remove files outside the test directory.')
        shutil.rmtree(self.root)

    def upload(self, content=b'%PDF-1.4\nfixture', **fields):
        return self.client.post('/upload', files={'pdf': ('test.pdf', content, 'application/pdf')}, data=fields)

    def test_homepage_is_served(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('PDF Translator', response.text)

    def test_upload_response_and_status_contract(self):
        with patch.object(main, 'start_job_thread') as start:
            response = self.upload()
        self.assertEqual(response.status_code, 200)
        job = response.json()['job']
        self.assertEqual(job['status'], 'queued')
        self.assertEqual(self.client.get('/job/' + job['job_id']).json(), job)
        self.assertEqual((self.root / job['job_id'] / 'original.pdf').read_bytes(), b'%PDF-1.4\nfixture')
        start.assert_called_once()

    def test_invalid_uploads_do_not_create_jobs(self):
        for body, fields in [(b'not a pdf', {}), (b'%PDF-', {'target_language': 'invalid'}),
                             (b'%PDF-', {'use_openai': 'true', 'openai_api_key': '  '})]:
            with self.subTest(fields=fields):
                self.assertEqual(self.upload(body, **fields).status_code, 400)
                self.assertEqual(jobs._jobs, {})

    def test_size_limit(self):
        with patch.object(main, 'MAX_UPLOAD_BYTES', 10):
            self.assertEqual(self.upload(b'%PDF-' + b'x' * 20).status_code, 413)
        self.assertEqual(jobs._jobs, {})

    def test_invalid_job_identifier(self):
        self.assertEqual(self.client.get('/job/not-a-uuid/pdf').status_code, 422)

    def test_unknown_job_cannot_download_an_existing_file(self):
        job_id = str(uuid4())
        (self.root / job_id).mkdir()
        (self.root / job_id / 'main.pdf').write_bytes(b'partial')
        self.assertEqual(self.client.get(f'/job/{job_id}/pdf').status_code, 404)

    def test_download_requires_success(self):
        job = jobs.create_job()
        (self.root / job.job_id / 'main.pdf').write_bytes(b'%PDF-result')
        url = f'/job/{job.job_id}/pdf'
        for state in (JobStatus.queued, JobStatus.latex_build, JobStatus.error):
            jobs.update_job(job.job_id, status=state)
            self.assertEqual(self.client.get(url).status_code, 409)
        jobs.update_job(job.job_id, status=JobStatus.done)
        self.assertEqual(self.client.get(url).content, b'%PDF-result')

    def test_start_failure_marks_job_failed(self):
        with patch.object(main, 'start_job_thread', side_effect=RuntimeError('start failed')):
            self.assertEqual(self.upload().status_code, 500)
        self.assertEqual(next(iter(jobs._jobs.values())).status, JobStatus.error)

    def test_scanned_pdf_is_an_error(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        job = jobs.create_job()
        path = self.root / job.job_id / 'original.pdf'
        with path.open('wb') as stream:
            writer.write(stream)
        jobs.run_job_in_background(job.job_id, path, 'de', False, None)
        result = jobs.get_job(job.job_id)
        self.assertEqual(result.status, JobStatus.error)
        self.assertIn('OCR', result.message)

    def test_unchanged_translation_is_still_success(self):
        job = jobs.create_job(use_openai=True)
        blocks = [Block(page=1, content='DNA', translated_latex='DNA')]
        with patch.object(pdf_processing, 'analyze_pdf', return_value=(blocks, 'en')), \
             patch.object(pdf_processing, 'translate_blocks', return_value=blocks), \
             patch.object(latex_build, 'build_and_compile'):
            jobs.run_job_in_background(job.job_id, Path('input.pdf'), 'de', True, 'fake')
        self.assertEqual(jobs.get_job(job.job_id).status, JobStatus.done)

    def test_partial_compiler_output_is_removed(self):
        def failed(*args, **kwargs):
            (kwargs['cwd'] / 'main.pdf').write_bytes(b'partial')
            raise subprocess.CalledProcessError(1, args[0])
        with patch.object(latex_build.subprocess, 'run', side_effect=failed):
            with self.assertRaisesRegex(RuntimeError, 'compilation failed'):
                latex_build.build_and_compile('job', [Block(page=1, content='Hello')])
        self.assertFalse((self.root / 'job' / 'main.pdf').exists())

    def test_compiler_timeout_and_missing_executable(self):
        for exc, message in [(subprocess.TimeoutExpired('pdflatex', 120), 'timed out'),
                             (FileNotFoundError(), 'not installed')]:
            with self.subTest(message=message), patch.object(latex_build.subprocess, 'run', side_effect=exc):
                with self.assertRaisesRegex(RuntimeError, message):
                    latex_build.build_and_compile('job', [])

    def test_compiler_error_is_reported(self):
        error = subprocess.CalledProcessError(1, 'pdflatex', output=b'x\n! Undefined control sequence.\n')
        with patch.object(latex_build.subprocess, 'run', side_effect=error):
            with self.assertRaisesRegex(RuntimeError, 'Undefined control sequence'):
                latex_build.build_and_compile('job', [])

    def test_success_requires_two_passes_and_a_pdf(self):
        def compiled(*args, **kwargs):
            (kwargs['cwd'] / 'main.pdf').write_bytes(b'%PDF-output')
        with patch.object(latex_build.subprocess, 'run', side_effect=compiled) as run:
            latex_build.build_and_compile('job', [])
        self.assertEqual(run.call_count, 2)
        self.assertIn('-no-shell-escape', run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs['timeout'], 120)
        with patch.object(latex_build.subprocess, 'run'):
            with self.assertRaisesRegex(RuntimeError, 'did not produce'):
                latex_build.build_and_compile('job', [])


class TranslationTests(unittest.TestCase):
    def translate(self, responses):
        client = Mock()
        client.chat.completions.create.side_effect = responses
        with patch('openai.OpenAI', return_value=client):
            return pdf_processing.translate_blocks(
                [Block(page=1, content='First'), Block(page=2, content='Second')],
                source_language='en', target_language='de', use_openai=True, openai_api_key='fake')

    def response(self, content, reason='stop'):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=reason)])

    def test_partial_translation_failure_is_not_silently_accepted(self):
        with self.assertRaisesRegex(RuntimeError, 'block 2'):
            self.translate([self.response('Erste'), RuntimeError('network failure')])

    def test_empty_and_truncated_translations_fail(self):
        for response in [self.response(''), self.response('partial', 'length')]:
            with self.subTest(response=response), self.assertRaises(RuntimeError):
                self.translate([response])

    def test_missing_key_fails_when_translation_requested(self):
        with self.assertRaisesRegex(RuntimeError, 'API key'):
            pdf_processing.translate_blocks([], source_language='en', target_language='de',
                                            use_openai=True, openai_api_key=None)

    def test_plain_text_escapes_special_characters(self):
        source = latex_build.render_latex('job', [Block(page=1, content=r'50% & a_b #1 $5 {x} \input{secret}')])
        self.assertIn(r'50\% \& a\_b \#1 \$5 \{x\}', source)
        self.assertNotIn(r'\input{secret}', source)
        self.assertNotIn('CJKutf8', source)

    def test_double_quotes_survive_german_babel(self):
        source = latex_build.render_latex('job', [Block(page=1, content='"alpha" <<x>>')])
        self.assertIn(r'\shorthandoff{"}', source)
        self.assertIn(r'\textquotedbl{}alpha\textquotedbl{}', source)
        self.assertNotIn('<<', source)

    def test_unsupported_unicode_is_replaced(self):
        source = latex_build.render_latex(
            'job', [Block(page=1, content='o\ufb03ce \u03b1 \u2265 x\u2082 a\u200bb\x0c')], target_language='en')
        self.assertIn(r'office {\ensuremath{\alpha}} \ensuremath{\geq} x\ensuremath{_{2}} ab', source)
        translated = latex_build.render_latex(
            'job', [Block(page=1, translated_latex='$x_1$ \u03b2')], target_language='es')
        self.assertIn(r'$x_1$ {\ensuremath{\beta}}', translated)
        self.assertIn('es-noquoting', translated)

    def test_script_digit_runs_and_math_letters_keep_their_meaning(self):
        converted = latex_build._replace_unsupported_unicode('$x\u00b2\u00b9 + a\u2081\u2082$ \U0001d42f = v')
        self.assertEqual(
            latex_build._replace_unsupported_unicode('$\\hat \U0001d465^\u03b1$'),
            r'$\hat {\ensuremath{x}}^{\ensuremath{\alpha}}$')
        self.assertEqual(
            converted, r'$x\ensuremath{^{21}} + a\ensuremath{_{12}}$ {\ensuremath{\mathbf{v}}} = v')

    def test_caption_keeps_its_own_label(self):
        source = latex_build.render_latex(
            'job', [Block(page=1, content='Figure 1: Result', element_type='figure_caption')])
        self.assertIn(r'\caption*{Figure 1: Result}', source)

    def test_code_fence_is_removed_from_translation(self):
        blocks = self.translate([self.response('```latex\nErste\n```'), self.response('Zweite')])
        self.assertEqual([b.translated_latex for b in blocks], ['Erste', 'Zweite'])

    def test_prompt_names_the_languages(self):
        prompt = pdf_processing._build_prompt(Block(page=1, content='Hello'), 'en', 'de')
        self.assertIn('from English to German', prompt)
        self.assertIn('Hello', prompt)

    def test_translated_math_is_preserved(self):
        math = r'$\Sigma x_i \leq 1$'
        source = latex_build.render_latex('job', [Block(page=1, translated_latex=math)], target_language='it')
        self.assertIn(math, source)
        self.assertIn(r'\usepackage[italian]{babel}', source)


if __name__ == '__main__':
    unittest.main()
