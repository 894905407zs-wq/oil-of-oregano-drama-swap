"""gpu_env picks the NVIDIA card on the cloud worker and leaves the Mac settings alone."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import gpu_env
try: import numpy  # noqa: F401  (once, here: the sys.modules patches below would drop it and numpy cannot be loaded twice)
except ImportError: pass


def fresh(platform, env=None, **modules):
    """gpu_env as a new process on `platform` would see it: no cached answer, no line said yet."""
    stack = [mock.patch.object(gpu_env, '_ort_cuda', None), mock.patch.object(gpu_env, '_said', set()),
             mock.patch.object(sys, 'platform', platform), mock.patch.dict(sys.modules, modules)]
    clean = {k: v for k, v in os.environ.items() if not k.startswith('LYMPHLOOP_')}
    stack.append(mock.patch.dict(os.environ, {**clean, **(env or {})}, clear=True))
    return stack


class run_in:
    def __init__(self, *a, **k): self.stack = fresh(*a, **k)
    def __enter__(self):
        for p in self.stack: p.start()
    def __exit__(self, *exc):
        for p in reversed(self.stack): p.stop()


def fake_ort(available, used=None, fail_cuda=False):
    """onnxruntime stand-in. `used` is what a CUDA session reports; `fail_cuda` makes the CUDA session raise."""
    calls = []

    def session(model, opts, providers):
        calls.append(providers)
        first = providers[0][0] if isinstance(providers[0], tuple) else providers[0]
        if first == gpu_env.CUDA and fail_cuda: raise RuntimeError('libcudnn.so.9: cannot open shared object file\nmore')
        got = (used or [gpu_env.CUDA, gpu_env.CPU]) if first == gpu_env.CUDA else [gpu_env.CPU]
        return SimpleNamespace(get_providers=lambda: got, providers=providers)

    ort = SimpleNamespace(InferenceSession=session, get_available_providers=lambda: available, preload_dlls=mock.Mock())
    return ort, calls


class Wanted(unittest.TestCase):
    def test_mac_stays_on_cpu_unless_asked(self):
        with run_in('darwin'): self.assertFalse(gpu_env.wanted())
        with run_in('darwin', {'LYMPHLOOP_GPU': '1'}): self.assertTrue(gpu_env.wanted())

    def test_linux_and_windows_try_the_card_unless_switched_off(self):
        with run_in('linux'): self.assertTrue(gpu_env.wanted())
        with run_in('win32'): self.assertTrue(gpu_env.wanted())
        with run_in('linux', {'LYMPHLOOP_GPU': '0'}): self.assertFalse(gpu_env.wanted())


class OrtSession(unittest.TestCase):
    def test_mac_gets_the_cpu_session_it_always_had(self):
        ort, calls = fake_ort([gpu_env.CUDA, gpu_env.CPU])   # even if a CUDA build were installed
        with run_in('darwin', onnxruntime=ort):
            gpu_env.ort_session('/m.onnx', None, 'LaMa')
        self.assertEqual(calls, [[gpu_env.CPU]])
        ort.preload_dlls.assert_not_called()

    def test_linux_with_card_runs_on_cuda_after_loading_the_pip_libraries(self):
        ort, calls = fake_ort([gpu_env.CUDA, gpu_env.CPU])
        with run_in('linux', {'LYMPHLOOP_GPU_ID': '1'}, onnxruntime=ort):
            s = gpu_env.ort_session('/m.onnx', None, 'LaMa')
        ort.preload_dlls.assert_called_once()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], (gpu_env.CUDA, {'device_id': 1, 'cudnn_conv_algo_search': 'HEURISTIC'}))
        self.assertEqual(s.get_providers()[0], gpu_env.CUDA)

    def test_cuda_runs_are_taken_one_at_a_time_and_cpu_runs_are_not_wrapped(self):
        import threading, time
        from concurrent.futures import ThreadPoolExecutor
        inside, most = [0], [0]
        guard = threading.Lock()

        def run(*args, **kwargs):
            with guard: inside[0] += 1; most[0] = max(most[0], inside[0])
            time.sleep(.02)
            with guard: inside[0] -= 1
            return ['out']

        def session(model, opts, providers):
            first = providers[0][0] if isinstance(providers[0], tuple) else providers[0]
            return SimpleNamespace(get_providers=lambda: [first], run=run, get_inputs=lambda: ['a', 'b'])

        ort = SimpleNamespace(InferenceSession=session, get_available_providers=lambda: [gpu_env.CUDA, gpu_env.CPU])
        with run_in('linux', onnxruntime=ort):
            s = gpu_env.ort_session('/m.onnx', None, 'LaMa')
            self.assertIsInstance(s, gpu_env.OneAtATime)
            self.assertEqual(s.get_inputs(), ['a', 'b'])          # everything but run passes straight through
            with ThreadPoolExecutor(6) as pool: outs = list(pool.map(lambda _: s.run(None, {}), range(12)))
        self.assertEqual(outs, [['out']] * 12)
        self.assertEqual(most[0], 1)
        with run_in('darwin', onnxruntime=ort):
            self.assertNotIsInstance(gpu_env.ort_session('/m.onnx', None, 'LaMa'), gpu_env.OneAtATime)

    def test_linux_without_gpu_build_uses_cpu(self):
        ort, calls = fake_ort([gpu_env.CPU])
        with run_in('linux', onnxruntime=ort):
            gpu_env.ort_session('/m.onnx', None, 'LaMa')
        self.assertEqual(calls, [[gpu_env.CPU]])

    def test_cuda_session_that_raises_falls_back_to_cpu(self):
        ort, calls = fake_ort([gpu_env.CUDA, gpu_env.CPU], fail_cuda=True)
        with run_in('linux', onnxruntime=ort):
            s = gpu_env.ort_session('/m.onnx', None, 'LaMa')
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1], [gpu_env.CPU])
        self.assertEqual(s.get_providers(), [gpu_env.CPU])

    def test_cuda_session_that_silently_landed_on_cpu_is_kept_and_reported(self):
        ort, calls = fake_ort([gpu_env.CUDA, gpu_env.CPU], used=[gpu_env.CPU])
        with run_in('linux', onnxruntime=ort), mock.patch.object(gpu_env, 'note') as note:
            s = gpu_env.ort_session('/m.onnx', None, 'LaMa')
        self.assertEqual(len(calls), 1)
        self.assertEqual(s.get_providers(), [gpu_env.CPU])
        self.assertIn('CPU', note.call_args[0][1])

    def test_switch_off_wins_over_an_installed_gpu_build(self):
        ort, calls = fake_ort([gpu_env.CUDA, gpu_env.CPU])
        with run_in('linux', {'LYMPHLOOP_GPU': '0'}, onnxruntime=ort):
            gpu_env.ort_session('/m.onnx', None, 'LaMa')
        self.assertEqual(calls, [[gpu_env.CPU]])


class Whisper(unittest.TestCase):
    def modules(self, devices, broken=False):
        made = []

        class Model:
            def __init__(self, name, **kw): self.name, self.kw = name, kw; made.append(kw)
            def transcribe(self, audio, **kw):
                if broken and self.kw['device'] == 'cuda': raise RuntimeError('Library libcublas.so.12 is not found')
                return iter(()), None

        return made, {'faster_whisper': SimpleNamespace(WhisperModel=Model),
                      'ctranslate2': SimpleNamespace(get_cuda_device_count=lambda: devices)}

    def test_mac_keeps_cpu_int8_with_the_callers_arguments(self):
        made, mods = self.modules(devices=1)
        with run_in('darwin', **mods): gpu_env.whisper_model('small.en', num_workers=4)
        self.assertEqual(made, [{'device': 'cpu', 'compute_type': 'int8', 'num_workers': 4}])

    def test_linux_with_card_uses_float16_on_cuda(self):
        made, mods = self.modules(devices=1)
        with run_in('linux', **mods): m = gpu_env.whisper_model('small', num_workers=4)
        self.assertEqual(made, [{'device': 'cuda', 'device_index': 0, 'compute_type': 'float16', 'num_workers': 4}])
        self.assertEqual(m.kw['device'], 'cuda')

    def test_linux_without_card_uses_cpu(self):
        made, mods = self.modules(devices=0)
        with run_in('linux', **mods): gpu_env.whisper_model('small')
        self.assertEqual(made, [{'device': 'cpu', 'compute_type': 'int8'}])

    def test_cuda_libraries_missing_at_first_run_fall_back_to_cpu(self):
        made, mods = self.modules(devices=1, broken=True)
        with run_in('linux', **mods): m = gpu_env.whisper_model('small')
        self.assertEqual([k['device'] for k in made], ['cuda', 'cpu'])
        self.assertEqual(m.kw['device'], 'cpu')

    def test_whisper_can_stay_on_cpu_while_the_card_is_used_elsewhere(self):
        made, mods = self.modules(devices=1)
        with run_in('linux', {'LYMPHLOOP_WHISPER_DEVICE': 'cpu'}, **mods): gpu_env.whisper_model('small')
        self.assertEqual(made, [{'device': 'cpu', 'compute_type': 'int8'}])


class SerializedCalls(unittest.TestCase):
    def test_an_engine_on_the_card_is_called_by_one_thread_at_a_time(self):
        import threading, time
        from concurrent.futures import ThreadPoolExecutor
        inside, most = [0], [0]
        guard = threading.Lock()

        class Engine:
            text_det = 'det'
            def __call__(self, img, **kw):
                with guard: inside[0] += 1; most[0] = max(most[0], inside[0])
                time.sleep(.02)
                with guard: inside[0] -= 1
                return img, kw

        e = gpu_env.Serialized(Engine())
        self.assertEqual(e.text_det, 'det')
        with ThreadPoolExecutor(6) as pool: outs = list(pool.map(lambda i: e(i, box_thresh=.5), range(12)))
        self.assertEqual(outs, [(i, {'box_thresh': .5}) for i in range(12)])
        self.assertEqual(most[0], 1)


class WhisperOtherFamily(unittest.TestCase):
    def test_the_song_skills_variable_keeps_whisper_on_cpu(self):
        made = []

        class Model:
            def __init__(self, name, **kw): made.append(kw)
            def transcribe(self, audio, **kw): return iter(()), None

        mods = {'faster_whisper': SimpleNamespace(WhisperModel=Model), 'ctranslate2': SimpleNamespace(get_cuda_device_count=lambda: 1)}
        with run_in('linux', {'REPLACE_PRODUCT_WHISPER_DEVICE': 'cpu'}, **mods):
            gpu_env.whisper_model('medium', cpu_threads=4, local_files_only=True)
        self.assertEqual(made, [{'device': 'cpu', 'compute_type': 'int8', 'cpu_threads': 4, 'local_files_only': True}])
        made.clear()
        with run_in('linux', **mods): gpu_env.whisper_model('medium', cpu_threads=4, local_files_only=True)
        self.assertEqual(made[0]['device'], 'cuda')
        self.assertEqual(made[0]['local_files_only'], True)


class WhisperModelFolder(unittest.TestCase):
    """A model name becomes the skill's own copy; a Linux worker fetches a missing one once."""
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name)
        self.env = {'REPLACE_PRODUCT_MODEL_CACHE': str(self.cache)}

    def prepare(self, name):
        (self.cache/name).mkdir(parents=True)
        for n in gpu_env._MODEL_FILES: (self.cache/name/n).write_text('x')

    def downloader(self, fail=False):
        calls = []

        def download_model(name, output_dir=None, **kw):
            calls.append((name, output_dir))
            if fail: raise OSError('Network is unreachable\nmore')
            Path(output_dir).mkdir(parents=True, exist_ok=True)
            for n in gpu_env._MODEL_FILES: (Path(output_dir)/n).write_text('x')

        return calls, SimpleNamespace(download_model=download_model)

    def test_a_prepared_model_is_used_from_the_skill_folder_on_every_platform(self):
        self.prepare('small')
        calls, fw = self.downloader()
        for platform in ('darwin', 'linux', 'win32'):
            with run_in(platform, self.env, faster_whisper=fw):
                self.assertEqual(gpu_env.whisper_path('small'), str(self.cache/'small'))
        self.assertEqual(calls, [])

    def test_mac_never_downloads_and_passes_the_name_on(self):
        calls, fw = self.downloader()
        with run_in('darwin', self.env, faster_whisper=fw): self.assertEqual(gpu_env.whisper_path('medium'), 'medium')
        self.assertEqual(calls, [])
        self.assertFalse((self.cache/'medium').exists())

    def test_linux_downloads_a_missing_model_once(self):
        calls, fw = self.downloader()
        with run_in('linux', self.env, faster_whisper=fw):
            self.assertEqual(gpu_env.whisper_path('medium'), str(self.cache/'medium'))
            self.assertEqual(gpu_env.whisper_path('medium'), str(self.cache/'medium'))
        self.assertEqual(calls, [('medium', str(self.cache/'medium'))])

    def test_the_download_can_be_switched_off(self):
        calls, fw = self.downloader()
        with run_in('linux', {**self.env, 'LYMPHLOOP_MODEL_FETCH': '0'}, faster_whisper=fw):
            self.assertEqual(gpu_env.whisper_path('medium'), 'medium')
        self.assertEqual(calls, [])

    def test_a_failed_download_leaves_the_name_for_the_callers_own_message(self):
        calls, fw = self.downloader(fail=True)
        with run_in('linux', self.env, faster_whisper=fw): self.assertEqual(gpu_env.whisper_path('medium'), 'medium')
        self.assertEqual(len(calls), 1)

    def test_a_half_written_folder_is_not_taken_for_a_model(self):
        (self.cache/'small').mkdir(); (self.cache/'small'/'config.json').write_text('{}')
        calls, fw = self.downloader()
        with run_in('darwin', self.env, faster_whisper=fw): self.assertEqual(gpu_env.whisper_path('small'), 'small')

    def test_paths_and_repository_ids_go_through_untouched(self):
        calls, fw = self.downloader()
        with run_in('linux', self.env, faster_whisper=fw):
            self.assertEqual(gpu_env.whisper_path(self.tmp.name), self.tmp.name)
            self.assertEqual(gpu_env.whisper_path('Systran/faster-whisper-medium'), 'Systran/faster-whisper-medium')
        self.assertEqual(calls, [])

    def test_whisper_model_loads_the_folder(self):
        self.prepare('small')
        names = []

        class Model:
            def __init__(self, name, **kw): names.append(name)
            def transcribe(self, audio, **kw): return iter(()), None

        mods = {'faster_whisper': SimpleNamespace(WhisperModel=Model), 'ctranslate2': SimpleNamespace(get_cuda_device_count=lambda: 0)}
        with run_in('linux', self.env, **mods): gpu_env.whisper_model('small', local_files_only=True)
        self.assertEqual(names, [str(self.cache/'small')])


class Install(unittest.TestCase):
    def test_gpu_wheel_is_written_last_at_the_pinned_version(self):
        ran = []

        def run(cmd, **kw):
            ran.append(cmd[3:] if cmd[1:3] == ['-m', 'pip'] else cmd[1:])
            return SimpleNamespace(stdout='{}', returncode=0)

        with run_in('linux'), mock.patch.object(gpu_env, '_pinned', lambda: None), \
                mock.patch.object(gpu_env, '_version', lambda d: '1.31.1' if d == 'onnxruntime' else None), \
                mock.patch.object(gpu_env.subprocess, 'run', run), mock.patch('builtins.print'):
            gpu_env.install()
        self.assertEqual(ran[:3], [['install', 'onnxruntime-gpu[cuda,cudnn]==1.31.1'],
                                   ['uninstall', '-y', 'onnxruntime'],
                                   ['install', '--force-reinstall', '--no-deps', 'onnxruntime-gpu==1.31.1']])

    def test_requirements_pin_wins_over_whatever_is_installed(self):
        ran = []

        def run(cmd, **kw):
            ran.append(cmd[3:] if cmd[1:3] == ['-m', 'pip'] else cmd[1:])
            return SimpleNamespace(stdout='{}', returncode=0)

        # a venv someone already moved to another GPU build, or one with no onnxruntime left at all
        for installed in ({'onnxruntime-gpu': '1.32.0'}, {}):
            ran.clear()
            with run_in('linux'), mock.patch.object(gpu_env, '_pinned', lambda: '1.31.1'), \
                    mock.patch.object(gpu_env, '_version', installed.get), \
                    mock.patch.object(gpu_env.subprocess, 'run', run), mock.patch('builtins.print'):
                gpu_env.install()
            self.assertEqual(ran[0], ['install', 'onnxruntime-gpu[cuda,cudnn]==1.31.1'])
            self.assertEqual(ran[2], ['install', '--force-reinstall', '--no-deps', 'onnxruntime-gpu==1.31.1'])

    def test_pin_is_read_from_this_skills_requirements(self):
        self.assertEqual(gpu_env._pinned(), '1.31.1')

    def test_works_without_oscompat_in_the_skills_that_do_not_ship_it(self):
        import importlib, builtins
        real = builtins.__import__

        def no_oscompat(name, *a, **k):
            if name == 'oscompat': raise ImportError(name)
            return real(name, *a, **k)

        with mock.patch.object(builtins, '__import__', no_oscompat):
            mod = importlib.reload(gpu_env)
        try: self.assertTrue(callable(mod.ort_session))
        finally: importlib.reload(gpu_env)

    def test_the_other_skill_family_can_switch_the_card_off_with_its_own_variable(self):
        with run_in('linux', {'REPLACE_PRODUCT_GPU': '0'}): self.assertFalse(gpu_env.wanted())

    def test_nothing_to_install_on_a_mac(self):
        with run_in('darwin'), self.assertRaises(SystemExit): gpu_env.install()


if __name__ == '__main__':
    unittest.main()
