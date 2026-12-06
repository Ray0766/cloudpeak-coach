"""OCR wrapper around RapidOCR (ONNX Runtime, CPU).

Reads one region of a frame and returns text lines with boxes mapped back to
full-frame pixel coordinates. The angle classifier is skipped (UI text is
upright) and the thread count is set explicitly: measured next to a running
game, the library default was about 5x slower than 4 fixed threads.

``threads`` is what the process uses, not only a per-model intra-op count:
RapidOCR's ONNX Runtime sessions (detection, recognition - one thread pool each)
get calm twins built from the same model files with ``session_options``
(``threads`` intra-op threads, one inter-op thread, sequential execution and no
spin-waiting: by default the pool threads keep spinning on their cores after
every run, which next to the game is CPU taken from it for nothing), and
OpenCV's own pool (the crops, resizes and template matches of every reader; one
thread per logical core by default) gets the same count. The library's own
spinning sessions are kept for ``busy`` reads only: while an offer is open the
offer read comes every 0.5 s, and starting on warm threads keeps it as fast as
before. Measured once on copies of real 1080p frames at the live cadence
(68 round frames, 29 offer frames x 2), before -> after: idle tick 6.39 -> 1.83
cores; the offer read without spinning took 335 ms instead of 284 ms.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .models import OcrLine

Roi = Sequence[float]  # left, top, right, bottom as fractions of the frame


def crop_and_scale(
    image: np.ndarray, roi: Roi, target_height: int
) -> tuple[np.ndarray, float, int, int]:
    """Crop ``roi`` out of ``image`` and scale it as if the full frame were ``target_height`` tall.

    Returns (crop, scale, x_offset, y_offset) where a point (x, y) in the crop maps
    back to the full frame as (x / scale + x_offset, y / scale + y_offset).
    """
    h, w = image.shape[:2]
    left, top, right, bottom = (float(v) for v in roi)
    x0 = max(0, min(w - 1, int(round(left * w))))
    y0 = max(0, min(h - 1, int(round(top * h))))
    x1 = max(x0 + 1, min(w, int(round(right * w))))
    y1 = max(y0 + 1, min(h, int(round(bottom * h))))
    crop = image[y0:y1, x0:x1]
    scale = 1.0
    if target_height and h > target_height:
        scale = target_height / float(h)
        import cv2

        new_w = max(1, int(round(crop.shape[1] * scale)))
        new_h = max(1, int(round(crop.shape[0] * scale)))
        crop = cv2.resize(crop, (new_w, new_h), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(crop), scale, x0, y0


def session_options(threads: int) -> Any:
    """ONNX Runtime options for one OCR model: ``threads`` intra-op threads (the calling thread
    included), one inter-op thread, operators run in sequence, and pool threads that sleep instead
    of spinning between runs."""
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.log_severity_level = 4
    opts.enable_cpu_mem_arena = False  # RapidOCR's own default
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.intra_op_num_threads = max(1, int(threads))
    opts.inter_op_num_threads = 1
    opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    opts.add_session_config_entry("session.inter_op.allow_spinning", "0")
    return opts


def calm_sessions(engine: Any, threads: int) -> list[tuple[Any, Any, Any]]:
    """For a RapidOCR engine's detection and recognition models: (the library's session wrapper,
    a session built from the same model file with ``session_options(threads)``, the library's own
    session). The wrapper runs the calm one from now on. The library loads its models lazily: this
    loads them now."""
    from onnxruntime import InferenceSession

    out = []
    for load in (engine._load_det_model, engine._load_rec_model):
        wrapper = load().session  # rapidocr's OrtInferSession; .session is the InferenceSession
        own = wrapper.session
        path = getattr(own, "_model_path", None)
        if not isinstance(path, (str, bytes)) or not path:
            continue
        calm = InferenceSession(path, sess_options=session_options(threads), providers=own.get_providers())
        wrapper.session = calm
        out.append((wrapper, calm, own))
    return out


class OcrEngine:
    def __init__(self, threads: int = 4, det_limit: int = 1280, min_conf: float = 0.5, spin_when_busy: bool = True) -> None:
        self.threads = int(threads)
        self.det_limit = int(det_limit)
        self.min_conf = float(min_conf)
        self.spin_when_busy = bool(spin_when_busy)
        self._engine = None
        self._pairs: list[tuple[Any, Any, Any]] = []
        self._busy = False

    @property
    def sessions(self) -> int:
        """Models running on calm sessions (``session_options``): 2 once loaded."""
        return len(self._pairs)

    def busy(self, on: bool) -> None:
        """Reads come often for a while (an offer is open): the library's spin-waiting sessions,
        whose threads are still warm from the last read, when ``spin_when_busy``; else the calm ones."""
        self._busy = bool(on)
        for wrapper, calm, own in self._pairs:
            wrapper.session = own if self._busy and self.spin_when_busy else calm

    def _ensure(self):
        if self._engine is None:
            import cv2
            from rapidocr import RapidOCR

            cv2.setNumThreads(max(1, self.threads))  # process-wide: every reader's OpenCV calls
            engine = RapidOCR(
                params={
                    "Global.log_level": "error",
                    "Det.limit_type": "max",
                    "Det.limit_side_len": self.det_limit,
                    "EngineConfig.onnxruntime.intra_op_num_threads": self.threads,
                    "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                }
            )
            try:
                self._pairs = calm_sessions(engine, self.threads)
            except Exception:  # another RapidOCR layout: its own sessions (spinning) still read the same
                self._pairs = []
            self._engine = engine
            self.busy(self._busy)
        return self._engine

    def warm_up(self) -> None:
        self._ensure()

    def read(
        self,
        image: np.ndarray,
        roi: Roi = (0.0, 0.0, 1.0, 1.0),
        target_height: int = 1080,
    ) -> list[OcrLine]:
        """OCR the ``roi`` of a BGR frame. Boxes are in full-frame pixels."""
        engine = self._ensure()
        crop, scale, x_off, y_off = crop_and_scale(image, roi, target_height)
        result = engine(crop, use_cls=False)
        txts = getattr(result, "txts", None)
        if not txts:
            return []
        boxes = np.asarray(result.boxes, dtype=float)
        scores = result.scores
        lines: list[OcrLine] = []
        for text, score, quad in zip(txts, scores, boxes):
            conf = float(score)
            if not text or conf < self.min_conf:
                continue
            xs = quad[:, 0] / scale + x_off
            ys = quad[:, 1] / scale + y_off
            lines.append(
                OcrLine(
                    text=str(text),
                    conf=conf,
                    box=(float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())),
                )
            )
        return lines
