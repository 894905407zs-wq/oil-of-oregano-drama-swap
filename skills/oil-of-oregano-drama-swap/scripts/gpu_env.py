#!/usr/bin/env python3
"""Where the local models run: on the NVIDIA card of a Linux / Windows machine that has one, on the processor otherwise.

The skill was tuned on a Mac (Apple Vision for text, LaMa on CPU threads of an 18-core M5 Pro). On the cloud worker
(8 vCPU + NVIDIA A10, 2026-12-16) the same settings left the card idle and the processor saturated: caption removal
for 13 reference clips took 5.3 h of a 9.5 h job, while the 100x generation itself took 10 min.

On macOS nothing changes: every function here answers "CPU" there unless LYMPHLOOP_GPU=1 is set by hand.

  LYMPHLOOP_GPU=0        never use the card (REPLACE_PRODUCT_GPU is read the same way)
  LYMPHLOOP_GPU=1        use it when one is found (the default on Linux and Windows)
  LYMPHLOOP_GPU_ID=n     which card (default 0)
  LYMPHLOOP_WHISPER_DEVICE=cpu   keep Whisper on the processor while LaMa and text recognition use the card
                                 (REPLACE_PRODUCT_WHISPER_DEVICE=cpu is read the same way)

Each model falls back to the processor when the card cannot be used, and says once on stderr which one it got, so a
slow run can be told from a fast one in the job log.

Speech models: a model name (small, medium) is looked up in the skill's own folder first (.runtime/models, where
bootstrap.py of the song skills puts small and small.en). On a Linux worker a missing one is downloaded into that
folder once, because the container's home (and the Hugging Face cache in it) is gone after every rebuild while the
plugin folder stays. 2026-12-17: `medium` was on no worker, and suno_cover_es.py asked for `small` by name while it
only existed in .runtime/models. LYMPHLOOP_MODEL_FETCH=0 switches the download off.

Run as a program:
  "$SKILL/.venv/bin/python" scripts/gpu_env.py             what each model will use on this machine (JSON)
  "$SKILL/.venv/bin/python" scripts/gpu_env.py --install   swap onnxruntime for onnxruntime-gpu in this venv (Linux worker, once)
  "$SKILL/.venv/bin/python" scripts/gpu_env.py --bench     time LaMa on this machine (seconds per 512x512 frame)
  "$SKILL/.venv/bin/python" scripts/gpu_env.py --models small medium   put these speech models into .runtime/models now
"""
from __future__ import annotations
try: import oscompat  # noqa: E402,F401  (first import: UTF-8 mode on Windows, see oscompat.py)
except ImportError: pass   # the song / es-MX skills carry this file without oscompat.py
import json, os, re, subprocess, sys, threading
from pathlib import Path

CUDA = 'CUDAExecutionProvider'
CPU = 'CPUExecutionProvider'
_OFF = ('0', 'off', 'false', 'no', 'cpu')
_ON = ('1', 'on', 'true', 'yes', 'cuda', 'gpu')
_lock = threading.Lock()
_ort_cuda = None
_said = set()


def wanted():
    """Should this machine try its graphics card at all. macOS keeps the settings the skill was tuned with."""
    v = (os.environ.get('LYMPHLOOP_GPU') or os.environ.get('REPLACE_PRODUCT_GPU') or '').strip().lower()
    if v in _OFF: return False
    if v in _ON: return True
    return sys.platform != 'darwin'


def device_id():
    v = os.environ.get('LYMPHLOOP_GPU_ID', '').strip()
    return int(v) if v.isdigit() else 0


def note(label, text):
    """One line per model and process on stderr (stdout carries the scripts' JSON)."""
    with _lock:
        if label in _said: return
        _said.add(label)
    print(f'[gpu_env] {label}: {text}', file=sys.stderr, flush=True)


def ort_cuda():
    """True when the onnxruntime of this venv can run on an NVIDIA card. The CUDA / cuDNN libraries that pip puts next
    to onnxruntime-gpu are loaded first (`preload_dlls`): without that call onnxruntime only looks in the system paths,
    and the worker image carries CUDA 12 while onnxruntime-gpu 1.28+ is built for CUDA 13."""
    global _ort_cuda
    if _ort_cuda is None:
        with _lock:
            if _ort_cuda is None:
                ok = False
                if wanted():
                    try:
                        import onnxruntime as ort
                        if CUDA in getattr(ort, 'get_available_providers', lambda: [])():
                            preload = getattr(ort, 'preload_dlls', None)
                            if preload:
                                try: preload()
                                except Exception: pass   # the session below then falls back and says so
                            ok = True
                    except Exception:
                        ok = False
                _ort_cuda = ok
    return _ort_cuda


def cuda_options():
    """HEURISTIC instead of onnxruntime's default EXHAUSTIVE search: the batch size (LaMa) and the line width (text
    recognition) change from call to call, and an exhaustive cuDNN search is repeated for every new input shape."""
    return {'device_id': device_id(), 'cudnn_conv_algo_search': 'HEURISTIC'}


class OneAtATime:
    """A CUDA session whose `run` is taken by one thread at a time. caption_lama.py calls the shared LaMa session from
    LYMPHLOOP_LAMA_WORKERS threads; on the CPU that is what makes it fast, on the card two overlapping runs crashed
    the whole clip (A10, onnxruntime-gpu 1.31.1, 2026-12-17: "CUDA error cudaErrorIllegalAddress" in LaMa's FFT
    Transpose node with 2 workers, clean with 1). The card computes one batch after another anyway."""
    def __init__(self, session): self._session = session; self._run_lock = threading.Lock()

    def run(self, *args, **kwargs):
        with self._run_lock: return self._session.run(*args, **kwargs)

    def __getattr__(self, name): return getattr(self._session, name)


class Serialized:
    """Any callable that runs on the card (a RapidOCR engine with its three CUDA sessions), taken by one thread at a
    time for the same reason as OneAtATime. Everything else about the object passes straight through."""
    def __init__(self, fn): self._fn = fn; self._call_lock = threading.Lock()

    def __call__(self, *args, **kwargs):
        with self._call_lock: return self._fn(*args, **kwargs)

    def __getattr__(self, name): return getattr(self._fn, name)


def ort_session(model, opts, label):
    """An onnxruntime session for `model`: on the card when it works, else the CPU session the skill always used."""
    import onnxruntime as ort
    if ort_cuda():
        try:
            s = ort.InferenceSession(str(model), opts, providers=[(CUDA, cuda_options()), CPU])
            if s.get_providers()[0] == CUDA:
                note(label, f'NVIDIA card {device_id()} ({CUDA})')
                return OneAtATime(s)
            note(label, 'CPU: the CUDA provider did not start (driver or CUDA / cuDNN libraries; run scripts/gpu_env.py)')
            return s
        except Exception as e:
            note(label, f'CPU: the CUDA session failed ({str(e).splitlines()[0][:160]})')
    elif wanted():
        note(label, 'CPU: this venv has no onnxruntime-gpu (run scripts/gpu_env.py --install on a machine with an NVIDIA card)')
    return ort.InferenceSession(str(model), opts, providers=[CPU])


_MODEL_FILES = ('model.bin', 'config.json', 'tokenizer.json')   # what transcribe_audio.py asks of a prepared model


def model_cache():
    """The skill's own model folder: .runtime/models next to scripts/, or where REPLACE_PRODUCT_MODEL_CACHE points."""
    v = (os.environ.get('REPLACE_PRODUCT_MODEL_CACHE') or os.environ.get('LYMPHLOOP_MODEL_CACHE') or '').strip()
    return Path(v).expanduser() if v else Path(__file__).resolve().parent.parent/'.runtime'/'models'


def _prepared(folder):
    return all((folder/n).is_file() and (folder/n).stat().st_size for n in _MODEL_FILES)


def whisper_path(name, fetch=None):
    """`name` as WhisperModel should get it: the folder of that model in the skill's own cache when it is there,
    else the name unchanged (faster-whisper then looks in its usual Hugging Face cache, as before).
    `fetch` downloads a missing model into the skill's cache first (public model files; nothing is uploaded). By
    default that happens on Linux only, where the worker's home does not survive a rebuild; a failed download leaves
    the name unchanged, so the caller's own "not cached" message still comes out."""
    name = str(name)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name) or Path(name).is_dir(): return name   # a path or owner/repo
    local = model_cache()/name
    if _prepared(local): return str(local)
    if fetch is None:
        fetch = sys.platform.startswith('linux') and os.environ.get('LYMPHLOOP_MODEL_FETCH', '').strip().lower() not in _OFF
    if not fetch: return name
    try:
        from faster_whisper import download_model
        local.parent.mkdir(parents=True, exist_ok=True)
        with open(local.parent/f'.{name}.lock', 'w') as lock:
            try:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX)   # jobs that start together: one downloads, the others wait for it
            except ImportError: pass               # Windows: no lock, the download itself is still whole-file
            if not _prepared(local):
                print(f'[gpu_env] Whisper {name}: downloading once into {local}', file=sys.stderr, flush=True)
                download_model(name, output_dir=str(local))
        if _prepared(local): return str(local)
    except Exception as e:
        note(f'Whisper {name}', f'not downloaded ({str(e).splitlines()[0][:160] if str(e) else type(e).__name__})')
    return name


def whisper_model(name, **kwargs):
    """A faster-whisper model: float16 on the card when CTranslate2 can reach it, else int8 on the processor exactly
    as before. `kwargs` go to WhisperModel either way (num_workers). The model itself comes from whisper_path()."""
    from faster_whisper import WhisperModel
    name = whisper_path(name)
    asked = (os.environ.get('LYMPHLOOP_WHISPER_DEVICE') or os.environ.get('REPLACE_PRODUCT_WHISPER_DEVICE') or '').strip().lower()
    if wanted() and asked != 'cpu':
        try:
            import ctranslate2
            if ctranslate2.get_cuda_device_count() > 0:
                import numpy as np
                m = WhisperModel(name, device='cuda', device_index=device_id(), compute_type='float16', **kwargs)
                # The CUDA libraries are loaded by the first run, not by the constructor: one second of silence proves
                # them here, where a failure can still fall back instead of killing a transcription half way.
                list(m.transcribe(np.zeros(16000, np.float32), language='en', vad_filter=False)[0])
                note('Whisper', f'NVIDIA card {device_id()} (float16)')
                return m
            note('Whisper', 'CPU: CTranslate2 sees no CUDA device')
        except Exception as e:
            note('Whisper', f'CPU: CUDA failed ({str(e).splitlines()[0][:160]})')
    return WhisperModel(name, device='cpu', compute_type='int8', **kwargs)


# ---------------------------------------------------------------- report / install / bench (run as a program)
def _version(dist):
    from importlib.metadata import PackageNotFoundError, version
    try: return version(dist)
    except PackageNotFoundError: return None


def _nvidia_smi():
    try:
        out = subprocess.run(['nvidia-smi', '--query-gpu=name,driver_version,memory.total,memory.used', '--format=csv,noheader'],
                             capture_output=True, text=True, timeout=20)
        return [line.strip() for line in out.stdout.splitlines() if line.strip()] if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def report():
    r = {'platform': sys.platform, 'gpu_wanted': wanted(), 'nvidia_smi': _nvidia_smi(),
         'onnxruntime': _version('onnxruntime'), 'onnxruntime_gpu': _version('onnxruntime-gpu'),
         'ctranslate2': _version('ctranslate2')}
    try:
        import onnxruntime as ort
        r['onnxruntime_providers'] = ort.get_available_providers()
    except Exception as e:
        r['onnxruntime_providers'] = f'import failed: {e}'
    try:
        import ctranslate2
        r['ctranslate2_cuda_devices'] = ctranslate2.get_cuda_device_count()
    except Exception as e:
        r['ctranslate2_cuda_devices'] = f'import failed: {e}'
    r['lama_and_text_recognition'] = 'NVIDIA card' if ort_cuda() else 'CPU'
    if wanted() and not ort_cuda():
        r['hint'] = ('no NVIDIA card or driver found (nvidia-smi)' if not r['nvidia_smi']
                     else 'run: "' + sys.executable + '" scripts/gpu_env.py --install')
    return r


def _pinned():
    """The onnxruntime version this skill's requirements.txt pins, so every venv ends on the tested one."""
    req = Path(__file__).resolve().parent.parent/'requirements.txt'
    if req.is_file():
        m = re.search(r'^onnxruntime(?:-gpu)?(?:\[[^\]]*\])?==([0-9][0-9A-Za-z.]*)', req.read_text(encoding='utf-8'), re.M)
        if m: return m.group(1)
    return None


def install():
    """Replace the CPU onnxruntime of this venv with the same version of onnxruntime-gpu plus the CUDA / cuDNN wheels.
    Both packages write the same `onnxruntime/` folder, and faster-whisper pulls the CPU one in again, so the order
    matters: the GPU wheel has to be the last one written. The version is the one requirements.txt pins (else the
    installed one). LYMPHLOOP_ORT_GPU_SPEC overrides the package, e.g. 'onnxruntime-gpu[cuda,cudnn]==1.26.0' (the
    last CUDA 12 line) for a driver older than CUDA 13 needs (580)."""
    if sys.platform == 'darwin': raise SystemExit('onnxruntime-gpu is for NVIDIA cards; nothing to install on macOS')
    v = _pinned() or _version('onnxruntime') or _version('onnxruntime-gpu')
    if not v: raise SystemExit('onnxruntime is neither pinned in requirements.txt nor installed in this venv')
    spec = os.environ.get('LYMPHLOOP_ORT_GPU_SPEC', '').strip() or f'onnxruntime-gpu[cuda,cudnn]=={v}'
    bare = spec.split('[')[0] + spec.split(']')[-1] if '[' in spec else spec
    pip = [sys.executable, '-m', 'pip']
    for cmd in ([*pip, 'install', spec],                                   # the CUDA / cuDNN wheels come with the extras
                [*pip, 'uninstall', '-y', 'onnxruntime'],                  # takes the shared files with it ...
                [*pip, 'install', '--force-reinstall', '--no-deps', bare]):  # ... so the GPU wheel is written again, last
        print('+ ' + ' '.join(cmd), file=sys.stderr, flush=True)
        subprocess.run(cmd, check=True)
    print(json.dumps(json.loads(subprocess.run([sys.executable, __file__], capture_output=True, text=True, check=True).stdout),
                     ensure_ascii=False, indent=1))


def bench(frames=8, rounds=3):
    """Seconds per 512x512 LaMa frame on this machine, after one warm-up call (downloads the model when missing)."""
    import time
    import numpy as np
    import caption_lama as lama
    s = lama.session(); names = [n.name for n in s.get_inputs()]
    rng = np.random.default_rng(0)
    img = rng.random((frames, 3, lama.SIDE, lama.SIDE), np.float32); msk = np.zeros((frames, 1, lama.SIDE, lama.SIDE), np.float32)
    msk[:, :, 380:470, 60:450] = 1.0
    s.run(None, {names[0]: img, names[1]: msk})
    t0 = time.monotonic()
    for _ in range(rounds): s.run(None, {names[0]: img, names[1]: msk})
    per = (time.monotonic() - t0) / (rounds * frames)
    return {'provider': s.get_providers()[0], 'frames_per_call': frames, 'seconds_per_frame': round(per, 4),
            'frames_per_second': round(1 / per, 1)}


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ''
    if arg == '--install': return install()
    if arg == '--models':
        got = {n: whisper_path(n, fetch=True) for n in sys.argv[2:]}
        print(json.dumps(got, ensure_ascii=False, indent=1))
        if any(Path(v).name != n or not _prepared(Path(v)) for n, v in got.items()): raise SystemExit(1)
        return
    out = bench() if arg == '--bench' else report()
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
